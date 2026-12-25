from typing import TYPE_CHECKING, cast

from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.utils.timezone import now

if TYPE_CHECKING:
    from monitor import models


def restore(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    Incident = cast("type[models.Incident]", apps.get_model("monitor", "Incident"))
    Measurement = cast(
        "type[models.Measurement]", apps.get_model("monitor", "Measurement")
    )
    Node = cast("type[models.Node]", apps.get_model("monitor", "Node"))
    Subscription = cast(
        "type[models.Subscription]", apps.get_model("monitor", "Subscription")
    )
    Cycle = apps.get_model("monitor", "Cycle")
    Cycle.objects.filter(finished__isnull=False, state="RUNNING").update(
        state="COMPLETED"
    )
    at = now()
    for sub in Subscription.objects.filter(stale=True, enabled=True):
        if Incident.objects.filter(subscription=sub, node=None, ended=None).exists():
            continue
        Incident.objects.create(
            subscription=sub,
            status="ERROR",
            started=at,
            partial=True,
            message=sub.load_error,
            changes=[dict(at=at.isoformat(), status="ERROR", message=sub.load_error)],
        )
    for node in (
        Node.objects.filter(incident=None).select_related("subscription").iterator()
    ):
        case = None
        last = ""
        for row in (
            Measurement.objects.filter(node=node)
            .order_by("created", "id")
            .only("created", "message", "status", "latency")
            .iterator()
        ):
            node.ping = row.latency
            if row.status == last:
                continue
            node.since = row.created
            if row.status != "UP" and not case:
                case = Incident(
                    subscription=node.subscription,
                    node=node,
                    started=row.created,
                    partial=not last,
                )
            last = row.status
            if case:
                case.changes.append(
                    dict(at=row.created.isoformat(), status=last, message=row.message)
                )
                if last == "UP":
                    case.ended = row.created
                    case.save()
                    case = None
                else:
                    case.status = last
                    case.message = row.message
        if case:
            if not node.active or not node.subscription.enabled:
                case.ended = at
            case.save()
        if last:
            node.save(update_fields=["ping", "since"])


class Migration(migrations.Migration):
    dependencies = [("monitor", "0003_pulse")]
    operations = [
        migrations.RunPython(restore, migrations.RunPython.noop),
        migrations.RunSQL(
            """
        INSERT INTO monitor_bucket(node_id,start,hours,checks,attempts,success,latency)
        SELECT node_id, date_trunc(unit, created, 'UTC'), h, count(*),
            sum(jsonb_array_length(attempts)), sum(success),
            sum(coalesce((SELECT sum((a->>'elapsed_ms')::float8) FROM jsonb_array_elements(attempts) a),0))
        FROM monitor_measurement CROSS JOIN (VALUES ('hour',1),('day',24)) AS periods(unit,h)
        GROUP BY 1,2,3
        """,
            "DELETE FROM monitor_bucket",
        ),
    ]
