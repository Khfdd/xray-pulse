import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections, connections
from django.db.models import QuerySet
from django.utils.timezone import now

from monitor.api import claim_api, run_api
from monitor.events import deliver_pending
from monitor.models import ApiJob, Bucket, Cycle, Delivery, Incident, Node, WorkerState
from monitor.worker import claim, pool, run_cycle
from services.xray import XrayValidator


def execute[*Args](fn: Callable[[*Args], None], *args: *Args) -> None:
    try:
        fn(*args)
    finally:
        connections.close_all()


def prune() -> None:
    cutoff = now() - timedelta(days=settings.HISTORY_DAYS)
    for rows in (
        Cycle.objects.filter(finished__lt=cutoff),
        Delivery.objects.filter(created__lt=cutoff, due=None),
        Incident.objects.filter(ended__lt=cutoff),
        Bucket.objects.filter(start__lt=cutoff - timedelta(days=1)),
        Node.objects.filter(active=False, measurements=None, incident=None),
    ):
        _purge(rows)


def _purge(rows: QuerySet) -> None:
    while ids := list(rows.order_by("pk").values_list("pk", flat=True)[:250]):
        rows.filter(pk__in=ids).delete()


def dispatch_api() -> None:
    # Claim only after a real Xray slot is available. Waiting work stays in SQL.
    if job := claim_api():
        run_api(job)


class Command(BaseCommand):
    def handle(self, *args: object, **options: object) -> None:
        cleanup = now()
        beat = now()
        api = set()
        jobs = set()
        delivery = None
        cleaner = None
        with ThreadPoolExecutor(max_workers=settings.PARALLELISM + 2) as executor:
            while True:
                close_old_connections()
                for job in jobs | api:
                    if job.done():
                        jobs.discard(job)
                        api.discard(job)
                        if exc := job.exception():
                            self.stderr.write(type(exc).__name__)
                if delivery not in jobs:
                    delivery = executor.submit(execute, deliver_pending)
                    jobs.add(delivery)
                if now() >= beat:
                    versions = XrayValidator().get_versions()
                    WorkerState.objects.update_or_create(
                        pk=1,
                        defaults=dict(
                            seen=now(),
                            versions=versions,
                            active=len(api) + len(jobs - {delivery, cleaner}),
                        ),
                    )
                    ApiJob.objects.filter(expires__lte=now()).delete()
                    beat = now() + timedelta(seconds=10)
                waiting = ApiJob.objects.filter(
                    claimed=False, expires__gt=now()
                ).count()
                queued = sum(not f.running() for f in api)
                for _ in range(min(waiting - queued, settings.PARALLELISM - len(api))):
                    api.add(pool.submit(execute, dispatch_api))
                while len(jobs - {delivery, cleaner}) < settings.PARALLELISM and (
                    cycle := claim()
                ):
                    jobs.add(executor.submit(execute, run_cycle, cycle))
                if now() >= cleanup and cleaner not in jobs:
                    cleaner = executor.submit(execute, prune)
                    jobs.add(cleaner)
                    cleanup = now() + timedelta(hours=12)
                time.sleep(0.5)
