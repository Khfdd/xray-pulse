import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections, connections
from django.utils.timezone import now

from monitor.events import deliver_pending
from monitor.models import Cycle, Delivery, Node
from monitor.worker import claim, run_cycle


def execute[*Args](fn: Callable[[*Args], None], *args: *Args) -> None:
    try:
        fn(*args)
    finally:
        connections.close_all()


class Command(BaseCommand):
    def handle(self, *args: object, **options: object) -> None:
        cleanup = now()
        jobs = set()
        delivery = None
        with ThreadPoolExecutor(max_workers=settings.PARALLELISM + 1) as executor:
            while True:
                close_old_connections()
                for job in list(jobs):
                    if job.done():
                        jobs.remove(job)
                        if exc := job.exception():
                            self.stderr.write(type(exc).__name__)
                if delivery not in jobs:
                    delivery = executor.submit(execute, deliver_pending)
                    jobs.add(delivery)
                while len(jobs) <= settings.PARALLELISM and (cycle := claim()):
                    jobs.add(executor.submit(execute, run_cycle, cycle))
                if now() >= cleanup:
                    cutoff = now() - timedelta(days=settings.HISTORY_DAYS)
                    Cycle.objects.filter(started__lt=cutoff).delete()
                    Delivery.objects.filter(created__lt=cutoff, due=None).delete()
                    Node.objects.filter(active=False, measurements=None).delete()
                    cleanup = now() + timedelta(hours=12)
                time.sleep(2)
