import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.utils.timezone import now
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .forms import http_url
from .models import ApiJob, Subscription, WorkerState


@csrf_exempt
@require_POST
def check(request: HttpRequest) -> JsonResponse:
    if not settings.API_TOKEN:
        return JsonResponse({"error": "API отключён"}, status=503)
    if request.headers.get("Authorization") != f"Bearer {settings.API_TOKEN}":
        return JsonResponse({"error": "Неверный токен"}, status=401)
    if request.content_type != "application/json":
        return JsonResponse({"error": "Нужен application/json"}, status=415)
    worker = WorkerState.objects.filter(pk=1).first()
    if not worker or not worker.alive or not worker.versions:
        return JsonResponse({"error": "Воркер или Xray недоступен"}, status=503)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or not isinstance(data.get("config"), dict):
            raise ValueError
        version = data.get(
            "version", "26.11.9" if "26.11.9" in worker.versions else worker.versions[0]
        )
        url = data.get("test_url", Subscription().test_url)
        count = data.get("count", 5)
        timeout = data.get("timeout", 10)
        if (
            version not in worker.versions
            or not isinstance(url, str)
            or len(url) > 2048
            or type(count) is not int
            or not 1 <= count <= 100
            or type(timeout) is not int
            or not 1 <= timeout <= 120
        ):
            raise ValueError
        http_url(url)
    except (ValidationError, ValueError, RecursionError):
        return JsonResponse(
            {"error": "Проверьте config, version, test_url, count и timeout"},
            status=400,
        )
    payload = json.dumps(
        dict(
            config=data["config"],
            url=url,
            version=version,
            count=count,
            timeout=timeout,
        )
    )
    job = ApiJob.objects.create(
        payload=payload, expires=now() + timedelta(seconds=settings.API_WAIT_SECONDS)
    )
    try:
        while now() < job.expires:
            response = (
                ApiJob.objects.filter(pk=job.pk)
                .values_list("response", flat=True)
                .first()
            )
            if response is not None:
                return JsonResponse(
                    response, status=503 if "error" in response else 200
                )
            time.sleep(0.15)
        return JsonResponse({"error": "Время ожидания истекло"}, status=504)
    finally:
        ApiJob.objects.filter(pk=job.pk).delete()


@transaction.atomic
def claim_api() -> ApiJob | None:
    job = (
        ApiJob.objects.select_for_update(skip_locked=True)
        .filter(claimed=False, expires__gt=now())
        .order_by("pk")
        .first()
    )
    if job:
        job.claimed = True
        job.save(update_fields=["claimed"])
    return job


def run_api(job: ApiJob) -> None:
    if job.expires <= now():
        return
    result = {"error": "Ошибка запуска проверки"}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            with subprocess.Popen(
                [sys.executable, "-m", "services.check"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env={**os.environ, "TMPDIR": tmp},
                start_new_session=True,
            ) as proc:
                try:
                    output, _ = proc.communicate(
                        job.payload.encode(),
                        timeout=max(0, (job.expires - now()).total_seconds()),
                    )
                    result = json.loads(output)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                    return
    finally:
        ApiJob.objects.filter(pk=job.pk, expires__gt=now()).update(
            response=result, payload=""
        )
