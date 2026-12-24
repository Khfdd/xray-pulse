from datetime import timedelta

from django.db import transaction
from django.utils.timezone import now

from services.notifications import Telegram, TemporaryFailure, Webhook

from .models import Delivery


def event(subscription, status, message, node=None, measurement=None):
    context = {
        "node_id": node.pk if node else 0,
        "status": status,
        "message": message,
        "subscription": subscription.name,
        "name": node.name if node else "Загрузка подписки",
        "position": node.position if node else "—",
        "latency": measurement.latency
        if measurement and measurement.latency is not None
        else "—",
        "success": measurement.success if measurement else 0,
        "total": len(measurement.attempts) if measurement else 0,
    }
    Delivery.objects.filter(
        subscription=subscription,
        context__node_id=context["node_id"],
        due__isnull=False,
    ).update(due=None, result="Заменено новым статусом")
    Delivery.objects.bulk_create(
        [
            Delivery(subscription=subscription, channel=channel, context=context)
            for channel in subscription.channels.filter(enabled=True)
        ]
    )


def send(channel, context):
    cls = Telegram if channel.kind == "telegram" else Webhook
    cls(channel.target, channel.chat_id).send(
        channel.proxy.url if channel.proxy_id else None,
        context["status"],
        context["message"],
        context["name"],
        channel.template,
        context,
    )


def deliver_pending():
    delays = [1, 5, 15]
    for _ in range(25):
        with transaction.atomic():
            item = (
                Delivery.objects.select_for_update(skip_locked=True)
                .filter(due__lte=now())
                .order_by("due", "pk")
                .first()
            )
            if not item:
                return
            item.due = now() + timedelta(minutes=2)
            item.save(update_fields=["due"])
        item.tries += 1
        item.due = None
        try:
            if item.channel.enabled:
                send(item.channel, item.context)
                item.result = "Доставлено"
            else:
                item.result = "Канал отключён"
        except TemporaryFailure as exc:
            item.result = str(exc) or "Ошибка соединения"
            if item.tries <= len(delays):
                item.due = now() + timedelta(minutes=delays[item.tries - 1])
        except Exception as exc:
            item.result = (
                str(exc) if str(exc).startswith("HTTP ") else type(exc).__name__
            )
        Delivery.objects.filter(pk=item.pk, due__isnull=False).update(
            tries=item.tries, due=item.due, result=item.result[:128]
        )
