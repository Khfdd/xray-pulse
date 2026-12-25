import json
from collections import Counter, defaultdict, deque

from django.db import transaction

from services.subscription import Config

from .models import Node, Subscription


def _key(config: Config) -> str:
    return json.dumps(
        {k: v for k, v in config.items() if k != "remarks"}, sort_keys=True
    )


def _name(config: Config) -> str:
    value = config.get("remarks")
    return value if isinstance(value, str) else ""


@transaction.atomic
def sync_nodes(subscription: Subscription, configs: list[Config]) -> list[Node]:
    by_config: defaultdict[str, deque[Node]] = defaultdict(deque)
    for node in subscription.nodes.select_for_update().filter(active=True):
        by_config[_key(node.config)].append(node)
    matches = []
    for config in configs:
        candidates = by_config[_key(config)]
        matches.append(candidates.popleft() if candidates else None)

    remaining: defaultdict[str, list[Node]] = defaultdict(list)
    for group in by_config.values():
        for node in group:
            remaining[_name(node.config)].append(node)
    counts = Counter(_name(c) for c, n in zip(configs, matches) if not n)
    subscription.nodes.filter(active=True).update(active=False)
    ordered = []
    for i, (config, match) in enumerate(zip(configs, matches), 1):
        node = match
        name = _name(config)
        if not node and name and counts[name] == 1 and len(remaining[name]) == 1:
            node = remaining[name][0]
        node = node or Node(subscription=subscription)
        node.position = i
        node.name = name or f"Конфигурация №{i}"
        node.raw = json.dumps(config, ensure_ascii=False)
        node.active = True
        node.save()
        ordered.append(node)
    return ordered
