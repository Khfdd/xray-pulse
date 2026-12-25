from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import (
    Avg,
    Count,
    Model,
    Prefetch,
    ProtectedError,
    Q,
    QuerySet,
)
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.timezone import now
from django.views.decorators.http import require_POST

from .events import send
from .forms import ChannelForm, ProxyForm, SubscriptionForm
from .incidents import close_cases
from .models import (
    ApiJob,
    Channel,
    Cycle,
    Delivery,
    Incident,
    Measurement,
    Node,
    Proxy,
    Subscription,
    WorkerState,
)
from .stats import PERIODS, period_start, summary
from .worker import enqueue, enqueue_nodes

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
    context["current_time"] = now()
    template = "content.html" if request.headers.get("HX-Request") else "page.html"
    return render(request, template, context)


def sidebar(request: HttpRequest) -> dict[str, object]:
    if not getattr(request.user, "is_superuser", False):
        return {}
    stars = (
        Subscription.objects.filter(favorites=request.user.pk)
        .only("name", "stale", "enabled")
        .annotate(
            critical=Count(
                "nodes",
                filter=Q(nodes__active=True, nodes__status__in=["DOWN", "ERROR"]),
            ),
            warning=Count(
                "nodes", filter=Q(nodes__active=True, nodes__status="DEGRADED")
            ),
        )
    )
    return dict(
        stars=stars,
        star_ids={s.pk for s in stars},
        open_count=Incident.objects.filter(ended=None).count(),
    )


@admin
def refresh_sidebar(request: HttpRequest) -> HttpResponse:
    return render(request, "stars.html", {"refresh": True})


@admin
def home(request: HttpRequest) -> HttpResponse:
    counts = Counter(
        dict(
            Node.objects.filter(active=True, subscription__enabled=True)
            .order_by()
            .values_list("status")
            .annotate(n=Count("pk"))
        )
    )
    queue = (
        Subscription.objects.filter(enabled=True)
        .filter(Q(lease=None) | Q(lease__lte=now()))
        .filter(Q(due__lte=now()) | ~Q(selected=[]))
        .count()
    )
    queue += ApiJob.objects.filter(claimed=False, expires__gt=now()).count()
    return _live(
        request,
        section="home",
        home=True,
        title="Home",
        worker=WorkerState.objects.first(),
        queue=queue,
        subscriptions=Subscription.objects.count(),
        locations=counts.total(),
        metrics=[
            (s, label, counts[s]) for s, label in statuses + [("PENDING", "Ожидают")]
        ],
        **summary(request.GET.get("period", "24h")),
    )


@admin
def incidents(request: HttpRequest) -> HttpResponse:
    cases = Incident.objects.select_related("subscription", "node").defer(
        "node__raw", "subscription__headers", "subscription__url"
    )
    tab = request.GET.get("tab", "open")
    if tab != "all":
        cases = cases.filter(ended__isnull=tab != "closed")
    q = request.GET.get("q", "")
    if q:
        cases = cases.filter(
            Q(node__name__icontains=q)
            | Q(subscription__name__icontains=q)
            | Q(message__icontains=q)
        )
    sub = request.GET.get("sub", "")
    if sub.isdecimal():
        cases = cases.filter(subscription_id=sub)
    level = request.GET.get("level")
    if level:
        cases = cases.filter(
            status__in=["DOWN", "ERROR"] if level == "critical" else ["DEGRADED"]
        )
    period = request.GET.get("period", "")
    if period in PERIODS:
        cases = cases.exclude(ended__lt=period_start(period))
    page = Paginator(cases, 50).get_page(request.GET.get("page"))
    key = request.GET.get("case", "")
    selected = cases.filter(pk=key).first() if key.isdecimal() else None
    selected = selected or next(iter(page), None)
    params = request.GET.copy()
    params.pop("case", None)
    links = params.urlencode()
    params.pop("page", None)
    attempts = None
    if selected and selected.node:
        attempts = selected.node.measurements.filter(
            created__gte=selected.started, created__lte=selected.ended or now()
        ).first()
    return _live(
        request,
        section="incidents",
        title="Инциденты",
        cases=page,
        case=selected,
        latest=attempts,
        links=links,
        pages=params.urlencode(),
        tab=tab,
        subscriptions=Subscription.objects.only("name"),
        periods=PERIODS,
    )


def _back(request: HttpRequest, pk: int) -> HttpResponse:
    target = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(target, {request.get_host()}):
        return redirect(target)
    return redirect("subscription", pk)


@admin
@require_POST
def favorite(request: HttpRequest, pk: int) -> HttpResponse:
    s = get_object_or_404(Subscription, pk=pk)
    if s.favorites.filter(pk=request.user.pk).exists():
        s.favorites.remove(request.user.pk)
    else:
        s.favorites.add(request.user.pk)
    return _back(request, pk)


@admin
@require_POST
def manual(request: HttpRequest, pk: int) -> HttpResponse:
    s = get_object_or_404(Subscription, pk=pk)
    ids = request.POST.getlist("single") or request.POST.getlist("nodes")
    if (
        ids
        and all(i.isdecimal() for i in ids)
        and enqueue_nodes(s, list(map(int, ids)))
    ):
        messages.success(request, "Проверка добавлена в очередь")
    else:
        messages.info(
            request, "Выберите активные узлы. Подписка должна быть включена и свободна."
        )
    return _back(request, pk)


@admin
def listing(request: HttpRequest, section: str = "subscriptions") -> HttpResponse:
    _, title, noun = sections[section]
    logs = []
    if section == "subscriptions":
        items = (
            Subscription.objects.defer("url", "headers")
            .filter(name__icontains=request.GET.get("q", ""))
            .annotate(
                total=Count("nodes", filter=Q(nodes__active=True)),
                ping=Avg("nodes__ping", filter=Q(nodes__active=True)),
                **{
                    code: Count(
                        "nodes", filter=Q(nodes__active=True, nodes__status=code)
                    )
                    for code, _ in statuses
                },
            )
            .prefetch_related(
                Prefetch(
                    "cycle_set",
                    queryset=Cycle.objects.filter(finished=None).order_by("-pk")[:1],
                    to_attr="running",
                )
            )
        )
        if request.GET.get("stars"):
            items = items.filter(favorites=request.user.pk)
        status = request.GET.get("status", "")
        if status in dict(statuses):
            items = items.filter(**{status + "__gt": 0})
    elif section == "channels":
        items = Channel.objects.select_related("proxy")
        logs = Delivery.objects.select_related("channel").order_by("-pk")[:30]
    else:
        items = Proxy.objects.all()
    if section != "subscriptions" and not request.GET.get("log"):
        first = items.first()
        return edit(request, section, first.pk if first else None)
    return _live(
        request,
        section=section,
        title=title,
        noun=noun,
        items=items,
        statuses=statuses,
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
            form.instance.selected = []
        saved = form.save()
        messages.success(request, "Изменения сохранены")
        if section == "subscriptions":
            if not saved.enabled:
                close_cases(saved, "Пауза")
            return redirect("subscription", saved.pk)
        return (
            redirect("/" + section + "/")
            if request.path.endswith("/new/")
            else redirect(f"/{section}/{saved.pk}/edit/")
        )
    return render(
        request,
        "edit.html",
        dict(
            form=form,
            section=section,
            noun=noun,
            item=form.instance if pk else None,
            title=title,
            peers=sections[section][0].Meta.model.objects.only("name"),
            related=list(Subscription.objects.filter(proxy_id=pk).only("name"))
            + list(Channel.objects.filter(proxy_id=pk).only("name"))
            if pk and section == "proxies"
            else [],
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
        sub.nodes.filter(active=True, name__icontains=request.GET.get("q", ""))
        .defer("raw")
        .prefetch_related(
            Prefetch(
                "measurements",
                queryset=Measurement.objects.only(
                    "node_id", "created", "status", "latency", "attempts", "success"
                )[:12],
                to_attr="last",
            )
        )
    )
    status = request.GET.get("status", "")
    if status in dict(statuses):
        nodes = nodes.filter(status=status)
    if request.GET.get("bad"):
        nodes = nodes.filter(status__in=["ERROR", "DOWN", "DEGRADED"])
    for item in nodes:
        scale(item.last)
    return _live(
        request,
        section="subscriptions",
        title=sub.name,
        sub=sub,
        nodes=nodes,
        statuses=statuses,
        cycle=Cycle.objects.filter(subscription=sub, finished=None).last(),
    )


def scale(rows: list[Measurement]) -> None:
    peak = max([r.latency or 0 for r in rows] + [1])
    for r in rows:
        r.height = max(5, round(100 * (r.latency or 0) / peak))


@admin
def node(request: HttpRequest, pk: int) -> HttpResponse:
    item = get_object_or_404(Node.objects.select_related("subscription"), pk=pk)
    period = request.GET.get("period", "24h")
    rows = list(item.measurements.filter(created__gte=period_start(period))[:100])
    return _live(
        request,
        section="subscriptions",
        title=item.name,
        node=item,
        rows=rows,
        **summary(period, item),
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
