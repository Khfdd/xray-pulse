import json
import uuid
from collections.abc import Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import timedelta
from statistics import median
from typing import NotRequired, TypedDict

from django.conf import settings
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils.timezone import now

from services.subscription import load
from services.xray import Attempt, ValidationError, XrayValidator

from .events import event
from .incidents import record_status
from .models import Cycle, Measurement, Node, Subscription
from .stats import accumulate
from .sync import sync_nodes

pool = ThreadPoolExecutor(max_workers=settings.PARALLELISM)
LEASE = timedelta(minutes=3)


class ProbeResult(TypedDict):
    status: str
    message: str
    attempts: NotRequired[list[Attempt]]
    success: NotRequired[int]
    latency: NotRequired[float | None]


def classify(samples: Sequence[float | None], threshold: float) -> str:
    if not samples:
        return "ERROR"
    ok = [s for s in samples if s is not None]
    if not ok:
        return "DOWN"
    return "DEGRADED" if len(ok) != len(samples) or median(ok) > threshold else "UP"


def _available() -> QuerySet[Subscription]:
    return Subscription.objects.filter(
        Q(lease=None) | Q(lease__lte=now()), enabled=True
    )


def enqueue(subscription: Subscription) -> bool:
    return bool(_available().filter(pk=subscription.pk, selected=[]).update(due=now()))


@transaction.atomic
def enqueue_nodes(subscription: Subscription, ids: list[int]) -> bool:
    s = _available().select_for_update().filter(pk=subscription.pk, selected=[]).first()
    if (
        not s
        or not ids
        or s.nodes.filter(active=True, pk__in=ids).count() != len(set(ids))
    ):
        return False
    s.selected = sorted(set(ids))
    s.save(update_fields=["selected"])
    return True


@transaction.atomic
def claim() -> Cycle | None:
    s = (
        _available()
        .select_for_update(skip_locked=True)
        .filter(Q(due__lte=now()) | ~Q(selected=[]))
        .order_by("due", "pk")
        .first()
    )
    if not s:
        return None
    Cycle.objects.filter(subscription=s, finished=None).update(
        finished=now(), state="FAILED", reason="Аренда истекла"
    )
    previous = (
        Cycle.objects.filter(
            subscription=s, state="COMPLETED", manual=False, done__gt=0
        )
        .order_by("-pk")
        .first()
    )
    estimate = (
        (previous.finished - previous.started).total_seconds() / previous.done
        if previous and previous.finished
        else None
    )
    s.owner = uuid.uuid4()
    s.lease = now() + LEASE
    s.save(update_fields=["lease", "owner"])
    return Cycle.objects.create(
        subscription=s, manual=bool(s.selected), estimate=estimate
    )


def _owned(s: Subscription) -> QuerySet[Subscription]:
    return Subscription.objects.filter(pk=s.pk, owner=s.owner, enabled=True, due=s.due)


def _refresh(s: Subscription) -> list[Node]:
    configs = None
    try:
        configs = load(
            s.url, json.loads(s.headers or "{}"), s.proxy.url if s.proxy else None
        )
        error = ""
    except Exception as exc:
        error = f"Ошибка загрузки: {type(exc).__name__}"
    with transaction.atomic():
        if not _owned(s).select_for_update().first():
            return []
        if configs is None:
            nodes = list(s.nodes.filter(active=True))
        else:
            nodes = sync_nodes(s, configs)
        if bool(error) != s.stale:
            event(s, "ERROR" if error else "UP", error or "Загрузка восстановлена")
        if error or s.stale:
            record_status(
                s,
                None,
                "ERROR" if error else "UP",
                error or "Загрузка восстановлена",
                now(),
            )
        _owned(s).update(stale=bool(error), load_error=error, lease=now() + LEASE)
        return nodes


def _probe(s: Subscription, node: Node) -> ProbeResult:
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
def _save(cycle: Cycle, node: Node, data: ProbeResult) -> None:
    s = cycle.subscription
    if not _owned(s).select_for_update().first():
        return
    result = Measurement.objects.create(node=node, cycle=cycle, **data)
    accumulate(result)
    cycle.done += 1
    cycle.save(update_fields=["done"])
    if result.status != "UP" or node.status != result.status:
        record_status(s, node, result.status, result.message, result.created)
    node.ping = result.latency
    if node.status != result.status:
        if node.status != "PENDING" or result.status != "UP":
            event(s, result.status, result.message, node, result)
        node.status = result.status
        node.since = result.created
    node.save(update_fields=["status", "since", "ping"])


def run_cycle(cycle: Cycle) -> None:
    s = cycle.subscription
    failure = ""
    try:
        batch = (
            list(s.nodes.filter(active=True, pk__in=s.selected))
            if cycle.manual
            else _refresh(s)
        )
        cycle.total = len(batch)
        Cycle.objects.filter(pk=cycle.pk, finished=None).update(total=len(batch))
        _run_batch(cycle, batch)
    except Exception as exc:
        failure = type(exc).__name__
        raise
    finally:
        _finish(cycle, failure)


def _finish(cycle: Cycle, failure: str) -> None:
    s = cycle.subscription
    with transaction.atomic():
        current = (
            Subscription.objects.select_for_update()
            .filter(pk=s.pk, owner=s.owner)
            .first()
        )
        if current:
            finished = now()
            cancelled = current.due != s.due or not current.enabled
            state = "CANCELLED" if cancelled else "FAILED" if failure else "COMPLETED"
            Cycle.objects.filter(pk=cycle.pk, finished=None).update(
                finished=finished, state=state, reason=failure
            )
            if not cancelled and not cycle.manual:
                current.due = finished + (
                    timedelta(seconds=30) if failure else timedelta(minutes=s.interval)
                )
                if not failure:
                    current.updated = finished
            current.selected = []
            current.owner = current.lease = None
            current.save(update_fields=["selected", "due", "updated", "owner", "lease"])


def _run_batch(cycle: Cycle, batch: list[Node]) -> None:
    s = cycle.subscription
    nodes = iter(batch)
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
