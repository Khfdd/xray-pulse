from datetime import datetime

from django.utils.timezone import now

from .models import Incident, Node, Subscription


def record_status(
    subscription: Subscription,
    node: Node | None,
    status: str,
    message: str,
    at: datetime,
) -> None:
    case = Incident.objects.filter(
        subscription=subscription, node=node, ended=None
    ).first()
    if not case:
        if status == "UP":
            return
        case = Incident(subscription=subscription, node=node, started=at)
    if status == case.status:
        return
    case.changes.append(dict(at=at.isoformat(), status=status, message=message))
    if status == "UP":
        case.ended = at
    else:
        case.status = status
        case.message = message
    case.save()


def close_cases(s: Subscription, reason: str, ids: list[int] | None = None) -> None:
    cases = Incident.objects.filter(subscription=s, ended=None)
    if ids is not None:
        cases = cases.filter(node_id__in=ids)
    at = now()
    rows = list(cases)
    for case in rows:
        case.ended = at
        case.changes.append(dict(at=at.isoformat(), status="STOP", message=reason))
    Incident.objects.bulk_update(rows, ["ended", "changes"], batch_size=500)
