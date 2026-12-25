import json
from collections import defaultdict, deque

from django.db import transaction

from services.subscription import Config

from .incidents import close_cases
from .models import Node, Subscription


def _name(config: Config) -> str:
    value = config.get("remarks")
    return value if isinstance(value, str) else ""


@transaction.atomic
def sync_nodes(subscription: Subscription, configs: list[Config]) -> list[Node]:
    previous: defaultdict[str | int, deque[Node]] = defaultdict(deque)
    for node in subscription.nodes.filter(active=True).select_for_update():
        previous[_name(node.config) or node.position].append(node)
    ordered, created, changed = [], [], []
    for i, config in enumerate(configs, 1):
        remarks = _name(config)
        name = remarks or f"Конфигурация №{i}"
        group = previous[remarks or i]
        raw = json.dumps(config, ensure_ascii=False)
        if group:
            node = group.popleft()
            if (node.position, node.name, node.raw) != (i, name, raw):
                node.position, node.name, node.raw = i, name, raw
                changed.append(node)
        else:
            node = Node(subscription=subscription, position=i, name=name, raw=raw)
            created.append(node)
        ordered.append(node)
    removed = [n.pk for group in previous.values() for n in group]
    if removed:
        close_cases(subscription, "Архив", removed)
        Node.objects.filter(pk__in=removed).update(active=False)
    Node.objects.bulk_create(created, batch_size=500)
    Node.objects.bulk_update(changed, ["position", "name", "raw"], batch_size=500)
    return ordered
