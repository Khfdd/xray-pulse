from django.core.management.base import BaseCommand, CommandError

from monitor.models import worker_alive


class Command(BaseCommand):
    def handle(self, *args: object, **options: object) -> None:
        if not worker_alive():
            raise CommandError("Нет сигнала воркера")
