from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import (
    Func,
    IntegerField,
    Model,
    Prefetch,
    ProtectedError,
    QuerySet,
    Sum,
)
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.timezone import now
from django.views.decorators.http import require_POST

from .events import send
from .forms import ChannelForm, ProxyForm, SubscriptionForm
from .models import Channel, Delivery, Measurement, Node, Proxy, Subscription
from .worker import enqueue

admin = user_passes_test(
    lambda u: isinstance(u, User) and u.is_active and u.is_superuser
)
sections = {
    "subscriptions": (SubscriptionForm, "Подписки", "подписку"),
    "proxies": (ProxyForm, "Прокси", "прокси"),
    "channels": (ChannelForm, "Уведомления", "канал"),
}
statuses = [
    ("UP", "Доступны"),
    ("DEGRADED", "Замедлены"),
    ("DOWN", "Недоступны"),
    ("ERROR", "Ошибки"),
]


def _live(request: HttpRequest, **context: object) -> HttpResponse:
    template = "content.html" if request.headers.get("HX-Request") else "page.html"
    return render(request, template, context)


@admin
def listing(request: HttpRequest, section: str = "subscriptions") -> HttpResponse:
    _, title, noun = sections[section]
    home = request.path == "/"
    metrics = []
    logs = []
    total = 0
    if section == "subscriptions":
        items = list(
            Subscription.objects.prefetch_related(
                Prefetch(
                    "nodes",
                    queryset=Node.objects.filter(active=True).only(
                        "subscription_id", "status"
                    ),
                    to_attr="current",
                )
            )
        )
        all_counts = Counter()
        for item in items:
            counts = Counter(n.status for n in item.current)
            item.summary = [
                (status, counts[status]) for status, _ in statuses if counts[status]
            ]
            item.up = counts["UP"]
            if item.enabled:
                all_counts.update(counts)
        total = all_counts.total()
        metrics = [(status, label, all_counts[status]) for status, label in statuses]
    elif section == "channels":
        items = Channel.objects.select_related("proxy")
        logs = Delivery.objects.select_related("channel").order_by("-pk")[:30]
    else:
        items = Proxy.objects.all()
    return _live(
        request,
        section=section,
        title="Обзор" if home else title,
        noun=noun,
        items=items,
        home=home,
        metrics=metrics,
        total=total,
        logs=logs,
    )


def _for_edit[T: Model](items: QuerySet[T], pk: int | None) -> T | None:
    return (
        get_object_or_404(items.select_for_update(), pk=pk) if pk is not None else None
    )


@admin
@transaction.atomic
def edit(request: HttpRequest, section: str, pk: int | None = None) -> HttpResponse:
    factory, title, noun = sections[section]
    data = request.POST if request.method == "POST" else None
    if factory is SubscriptionForm:
        form = SubscriptionForm(
            data, instance=_for_edit(Subscription.objects.all(), pk)
        )
    elif factory is ChannelForm:
        form = ChannelForm(data, instance=_for_edit(Channel.objects.all(), pk))
    else:
        form = ProxyForm(data, instance=_for_edit(Proxy.objects.all(), pk))
    if form.is_valid():
        if section == "subscriptions":
            form.instance.due = now()
        saved = form.save()
        messages.success(request, "Изменения сохранены")
        if section == "subscriptions":
            return redirect("subscription", saved.pk)
        return redirect("/" + section + "/")
    return render(
        request,
        "edit.html",
        dict(
            form=form,
            section=section,
            noun=noun,
            item=form.instance if pk else None,
            title=title,
        ),
    )


@admin
def delete(request: HttpRequest, section: str, pk: int) -> HttpResponse:
    item = get_object_or_404(sections[section][0].Meta.model, pk=pk)
    if request.method == "POST":
        try:
            item.delete()
            messages.success(request, "Запись удалена")
        except ProtectedError:
            messages.error(request, "Прокси используется подпиской или каналом")
        return redirect("/" + section + "/")
    return render(
        request, "delete.html", dict(item=item, section=section, title="Удаление")
    )


@admin
def subscription(request: HttpRequest, pk: int) -> HttpResponse:
    sub = get_object_or_404(Subscription, pk=pk)
    nodes = (
        sub.nodes.filter(active=True)
        .defer("raw")
        .prefetch_related(
            Prefetch(
                "measurements", queryset=Measurement.objects.all()[:1], to_attr="last"
            )
        )
    )
    return _live(request, section="subscriptions", title=sub.name, sub=sub, nodes=nodes)


@admin
def node(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(Node.objects.select_related("subscription"), pk=pk)
    history = item.measurements.all()
    sums = history.aggregate(
        success=Sum("success"),
        total=Sum(
            Func("attempts", function="jsonb_array_length", output_field=IntegerField())
        ),
    )
    rows = list(history[:100])
    total = sums["total"]
    uptime = round(100 * sums["success"] / total, 2) if total else None
    peak = max([r.latency or 0 for r in rows] + [1])
    for r in rows:
        r.height = max(3, round(100 * (r.latency or 0) / peak))
    return _live(
        request,
        section="subscriptions",
        title=item.name,
        node=item,
        rows=rows,
        uptime=uptime,
        oldest=rows[-1].created if rows else None,
    )


@admin
@require_POST
def check(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(Subscription, pk=pk)
    if enqueue(item):
        messages.success(request, "Проверка добавлена в очередь")
    else:
        messages.info(request, "Проверка уже запущена или мониторинг отключён")
    return redirect("subscription", pk)


@admin
@require_POST
def test_channel(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(Channel, pk=pk)
    try:
        send(
            item,
            dict(
                status="UP",
                name="Тест",
                subscription="Pulse",
                position=1,
                latency=100,
                success=5,
                total=5,
                message="Тестовое сообщение",
            ),
        )
        messages.success(request, "Сообщение отправлено")
    except Exception as exc:
        messages.error(request, f"Ошибка отправки: {type(exc).__name__}")
    return redirect("/channels/")
