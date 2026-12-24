import json
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import timedelta
from statistics import median

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from services.subscription import load
from services.xray import ValidationError, XrayValidator

from .events import event
from .models import Cycle, Measurement, Subscription
from .sync import sync_nodes

pool = ThreadPoolExecutor(max_workers=settings.PARALLELISM)
LEASE = timedelta(minutes=3)


def classify(samples, threshold):
    if not samples:
        return "ERROR"
    ok = [s for s in samples if s is not None]
    if not ok:
        return "DOWN"
    return "DEGRADED" if len(ok) != len(samples) or median(ok) > threshold else "UP"


def _available():
    return Subscription.objects.filter(
        Q(lease=None) | Q(lease__lte=now()), enabled=True
    )


def enqueue(subscription):
    return bool(_available().filter(pk=subscription.pk).update(due=now()))


@transaction.atomic
def claim():
    s = (
        _available()
        .select_for_update(skip_locked=True)
        .filter(due__lte=now())
        .order_by("due", "pk")
        .first()
    )
    if not s:
        return None
    s.owner = uuid.uuid4()
    s.lease = now() + LEASE
    s.save(update_fields=["lease", "owner"])
    return Cycle.objects.create(subscription=s)


def _owned(s):
    return Subscription.objects.filter(pk=s.pk, owner=s.owner, enabled=True, due=s.due)


def _refresh(s):
    try:
        configs = load(
            s.url, json.loads(s.headers or "{}"), s.proxy.url if s.use_proxy else None
        )
        error = ""
    except Exception as exc:
        error = f"Ошибка загрузки: {type(exc).__name__}"
    with transaction.atomic():
        if not _owned(s).select_for_update().first():
            return []
        if error:
            nodes = list(s.nodes.filter(active=True))
        else:
            nodes = sync_nodes(s, configs)
        if bool(error) != s.stale:
            event(s, "ERROR" if error else "UP", error or "Загрузка восстановлена")
        _owned(s).update(stale=bool(error), load_error=error, lease=now() + LEASE)
        return nodes


def _probe(s, node):
    try:
        attempts = XrayValidator().check_connection(
            s.version, s.test_url, node.config, s.count, s.timeout
        )
        samples = [a["elapsed_ms"] for a in attempts]
        ok = [v for v in samples if v is not None]
        status = classify(samples, s.threshold)
        info = next((a["error"] for a in attempts if a["error"]), "")
        if not info:
            info = (
                "Высокая задержка" if status == "DEGRADED" else "Соединение установлено"
            )
        return dict(
            status=status,
            attempts=attempts,
            success=len(ok),
            latency=median(ok) if ok else None,
            message=info,
        )
    except Exception as exc:
        return dict(
            status="ERROR",
            message=str(exc)
            if isinstance(exc, ValidationError)
            else f"Ошибка Xray: {type(exc).__name__}",
        )


@transaction.atomic
def _save(cycle, node, data):
    s = cycle.subscription
    if not _owned(s).select_for_update().first():
        return
    result = Measurement.objects.create(node=node, cycle=cycle, **data)
    if node.status != result.status:
        if node.status != "PENDING" or result.status != "UP":
            event(s, result.status, result.message, node, result)
        node.status = result.status
        node.save(update_fields=["status"])


def run_cycle(cycle):
    s = cycle.subscription
    nodes = iter(_refresh(s))
    running = {}
    try:
        while _owned(s).update(lease=now() + LEASE):
            while len(running) < settings.PARALLELISM:
                node = next(nodes, None)
                if node is None:
                    break
                running[pool.submit(_probe, s, node)] = node
            if not running:
                break
            done, _ = wait(running, timeout=20, return_when=FIRST_COMPLETED)
            for future in done:
                _save(cycle, running.pop(future), future.result())
    finally:
        for future in running:
            future.cancel()
        while running:
            done, _ = wait(running, timeout=20)
            for future in done:
                running.pop(future)
            if running:
                Subscription.objects.filter(pk=s.pk, owner=s.owner).update(
                    lease=now() + LEASE
                )
    with transaction.atomic():
        finished = now()
        Cycle.objects.filter(pk=cycle.pk).update(finished=finished)
        current = Subscription.objects.filter(pk=s.pk, owner=s.owner)
        current.filter(due=s.due).update(
            due=finished + timedelta(minutes=s.interval), updated=finished
        )
        current.update(owner=None, lease=None)
