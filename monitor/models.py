import json
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import quote

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.timezone import now

from services.subscription import Config

from .fields import Secret


class Named(models.Model):
    name = models.CharField("Название", max_length=200)

    class Meta:
        abstract = True
        ordering = ["id"]

    def __str__(self) -> str:
        return self.name


class Proxy(Named):
    scheme = models.CharField(
        "Протокол", max_length=8, choices=[("http", "HTTP"), ("socks5", "SOCKS5")]
    )
    host = models.CharField("Адрес", max_length=255)
    port = models.PositiveIntegerField(
        "Порт", validators=[MinValueValidator(1), MaxValueValidator(65535)]
    )
    username = models.CharField("Логин", max_length=255, blank=True)
    password = Secret("Пароль", blank=True)

    @property
    def url(self) -> str:
        auth = (
            f"{quote(self.username, safe='')}:{quote(self.password, safe='')}@"
            if self.username
            else ""
        )
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{self.scheme}://{auth}{host}:{self.port}"


class Channel(Named):
    kind = models.CharField(
        "Тип", max_length=10, choices=[("telegram", "Telegram"), ("webhook", "Webhook")]
    )
    target = Secret("Токен Telegram или URL webhook")
    chat_id = models.CharField("Chat ID для Telegram", max_length=100, blank=True)
    topic_id = models.PositiveIntegerField(
        "Topic ID", null=True, blank=True, validators=[MinValueValidator(1)]
    )
    api_url = models.CharField("Telegram API URL", max_length=2048, blank=True)
    template = models.TextField(
        "Шаблон",
        default="{status} · {subscription} / {name}\n{success}/{total} · {latency} мс\n{message}",
    )
    proxy = models.ForeignKey(
        Proxy,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Прокси отправки",
    )
    enabled = models.BooleanField("Включён", default=True)


class Subscription(Named):
    if TYPE_CHECKING:
        nodes: models.Manager["Node"]
        current: list["Node"]
        summary: list[tuple[str, int]]
        up: int

    url = Secret("URL подписки")
    headers = Secret("HTTP-заголовки (JSON)", default="{}", blank=True)
    proxy = models.ForeignKey(
        Proxy,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Прокси загрузки",
    )
    version = models.CharField("Версия Xray", max_length=64)
    test_url = models.URLField(
        "URL проверки", default="https://www.gstatic.com/generate_204", max_length=2048
    )
    interval = models.PositiveIntegerField(
        "Интервал, мин",
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(43200)],
    )
    count = models.PositiveSmallIntegerField(
        "Запросов", default=5, validators=[MinValueValidator(1), MaxValueValidator(100)]
    )
    timeout = models.PositiveSmallIntegerField(
        "Таймаут, с",
        default=10,
        validators=[MinValueValidator(1), MaxValueValidator(120)],
    )
    threshold = models.PositiveIntegerField(
        "Порог, мс", default=1000, validators=[MinValueValidator(1)]
    )
    channels = models.ManyToManyField(Channel, blank=True, verbose_name="Уведомления")
    enabled = models.BooleanField("Мониторинг включён", default=True)
    due = models.DateTimeField(default=now, db_index=True)
    selected = models.JSONField(default=list)
    favorite = models.BooleanField(default=False)
    lease = models.DateTimeField(null=True)
    owner = models.UUIDField(null=True)
    stale = models.BooleanField(default=False)
    load_error = models.CharField(max_length=200, blank=True)
    updated = models.DateTimeField(null=True)

    @property
    def busy(self) -> bool:
        return bool(self.selected or (self.lease and self.lease > now()))


class Node(models.Model):
    if TYPE_CHECKING:
        measurements: models.Manager["Measurement"]
        last: list["Measurement"]

    subscription = models.ForeignKey(
        Subscription, on_delete=models.CASCADE, related_name="nodes"
    )
    position = models.PositiveIntegerField()
    name = models.TextField()
    raw = Secret()
    active = models.BooleanField(default=True)
    since = models.DateTimeField(null=True)
    ping = models.FloatField(null=True)
    status = models.CharField(max_length=10, default="PENDING")

    @property
    def config(self) -> Config:
        return json.loads(self.raw)

    class Meta:
        ordering = ["position", "id"]


class Cycle(models.Model):
    subscription = models.ForeignKey(Subscription, on_delete=models.CASCADE)
    started = models.DateTimeField(auto_now_add=True, db_index=True)
    finished = models.DateTimeField(null=True)
    state = models.CharField(max_length=16, default="RUNNING")
    reason = models.CharField(max_length=200, blank=True)
    manual = models.BooleanField(default=False)
    done = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    estimate = models.FloatField(null=True)

    @property
    def eta(self) -> str:
        elapsed = (now() - self.started).total_seconds()
        rate = elapsed / self.done if self.done else self.estimate
        if not rate or not self.total:
            return "—"
        return str(timedelta(seconds=round(rate * (self.total - self.done))))


class Measurement(models.Model):
    height: int
    node = models.ForeignKey(
        Node, on_delete=models.CASCADE, related_name="measurements"
    )
    cycle = models.ForeignKey(Cycle, on_delete=models.CASCADE)
    created = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=10)
    latency = models.FloatField(null=True)
    attempts = models.JSONField(default=list)
    success = models.PositiveIntegerField(default=0)
    message = models.TextField(blank=True)

    class Meta:
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["node", "-id"]),
            models.Index(fields=["node", "created"]),
            models.Index(fields=["created"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["node", "cycle"], name="node_cycle")
        ]


class Delivery(models.Model):
    channel = models.ForeignKey(Channel, on_delete=models.CASCADE)
    subscription = models.ForeignKey(Subscription, on_delete=models.CASCADE, null=True)
    context = models.JSONField()
    created = models.DateTimeField(auto_now_add=True)
    due = models.DateTimeField(default=now, null=True, db_index=True)
    tries = models.PositiveSmallIntegerField(default=0)
    result = models.CharField(max_length=128, default="В очереди")


class WorkerState(models.Model):
    seen = models.DateTimeField(default=now)
    versions = models.JSONField(default=list)
    active = models.PositiveIntegerField(default=0)

    @property
    def alive(self) -> bool:
        return self.seen >= now() - timedelta(seconds=30)


def worker_alive() -> bool:
    return WorkerState.objects.filter(
        pk=1, seen__gte=now() - timedelta(seconds=30)
    ).exists()


class ApiJob(models.Model):
    payload = Secret()
    expires = models.DateTimeField(db_index=True)
    claimed = models.BooleanField(default=False)
    response = models.JSONField(null=True)


class Incident(models.Model):
    subscription = models.ForeignKey(Subscription, on_delete=models.CASCADE)
    node = models.ForeignKey(Node, null=True, on_delete=models.CASCADE)
    started = models.DateTimeField(default=now, db_index=True)
    ended = models.DateTimeField(null=True, db_index=True)
    partial = models.BooleanField(default=False)
    status = models.CharField(max_length=12)
    message = models.TextField()
    changes = models.JSONField(default=list)

    class Meta:
        ordering = ["-started"]
        constraints = [
            models.UniqueConstraint(
                fields=["node"],
                condition=models.Q(ended=None, node__isnull=False),
                name="open_node",
            ),
            models.UniqueConstraint(
                fields=["subscription"],
                condition=models.Q(ended=None, node=None),
                name="open_source",
            ),
        ]

    @property
    def duration(self) -> str:
        return ("≥ " if self.partial else "") + str(
            (self.ended or now()) - self.started
        ).split(".")[0]

    def downtime(self, start: datetime, end: datetime) -> float:
        until = min(self.ended or end, end)
        seconds = 0.0
        for change in reversed(self.changes):
            at = datetime.fromisoformat(change["at"])
            if change["status"] == "DOWN":
                seconds += max(0, (until - max(start, at)).total_seconds())
            until = at
        return seconds


class Bucket(models.Model):
    node = models.ForeignKey(Node, on_delete=models.CASCADE)
    start = models.DateTimeField(db_index=True)
    hours = models.PositiveSmallIntegerField()
    checks = models.PositiveIntegerField()
    attempts = models.PositiveIntegerField()
    success = models.PositiveIntegerField()
    latency = models.FloatField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["node", "hours", "start"], name="node_bucket"
            )
        ]
