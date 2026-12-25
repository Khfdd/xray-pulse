from datetime import datetime, timedelta
from statistics import median, quantiles

from django.db import connection
from django.utils.timezone import now

from .models import Incident, Measurement, Node

PERIODS = {"1h": 1, "6h": 6, "24h": 24, "7d": 168, "30d": 720}


def accumulate(row: Measurement) -> None:
    latency = sum(a["elapsed_ms"] or 0 for a in row.attempts)
    with connection.cursor() as cur:
        cur.execute(
            """
        INSERT INTO monitor_bucket(node_id,start,hours,checks,attempts,success,latency)
        SELECT %s,date_trunc(unit,%s::timestamptz,'UTC'),h,1,%s,%s,%s
        FROM (VALUES ('hour',1),('day',24)) AS periods(unit,h)
        ON CONFLICT (node_id,hours,start) DO UPDATE SET
        checks=monitor_bucket.checks+1, attempts=monitor_bucket.attempts+excluded.attempts,
        success=monitor_bucket.success+excluded.success,latency=monitor_bucket.latency+excluded.latency
        """,
            [row.node_id, row.created, len(row.attempts), row.success, latency],
        )


def period_start(period: str) -> datetime:
    return now() - timedelta(hours=PERIODS.get(period, 24))


def summary(period: str, node: Node | None = None) -> dict[str, object]:
    hours = PERIODS.get(period, 24)
    end = now()
    start = end - timedelta(hours=hours)
    size = 24 if hours > 168 else 1
    boundary = start.replace(minute=0, second=0, microsecond=0)
    if size == 24:
        boundary = boundary.replace(hour=0)
    boundary += timedelta(hours=size)
    # Use raw attempts for the leading partial bucket and short, sub-hour charts.
    if hours <= 6:
        boundary = end
    n = node.pk if node else None
    step = (
        max(60, int((end - start).total_seconds() / 48)) if hours <= 6 else size * 3600
    )
    origin = boundary if hours > 6 else start
    first = int((start - origin).total_seconds() // step)
    last = int((end - origin).total_seconds() // step)
    points = {i: [0.0, 0.0, 0.0, 0.0, 0.0] for i in range(first, last + 1)}
    with connection.cursor() as cur:
        cur.execute(
            """
        SELECT start, sum(checks),sum(attempts),sum(success),sum(latency) FROM monitor_bucket
          WHERE hours=%s AND start>=%s AND start<%s AND (%s::bigint IS NULL OR node_id=%s)
        GROUP BY start
        UNION ALL
        SELECT created,1,jsonb_array_length(attempts),success,
          coalesce((SELECT sum((a->>'elapsed_ms')::float8) FROM jsonb_array_elements(attempts) a),0)
          FROM monitor_measurement WHERE created>=%s AND created<%s AND (%s::bigint IS NULL OR node_id=%s)
        """,
            [size, boundary, end, n, n, start, min(boundary, end), n, n],
        )
        for at, *values in cur:
            p = points[int((at - origin).total_seconds() // step)]
            for i, value in enumerate(values):
                p[i] += value
    cases = Incident.objects.filter(started__gte=start, started__lt=end)
    if node:
        cases = cases.filter(node=node)
    for at in cases.values_list("started", flat=True):
        points[int((at - origin).total_seconds() // step)][4] += 1
    checks, total, ok, lat, count = map(sum, zip(*points.values()))
    charts = []
    for label, unit, values in [
        (
            "Доступность",
            "%",
            [100 * p[2] / p[1] if p[1] else None for p in points.values()],
        ),
        (
            "Средняя задержка",
            "мс",
            [p[3] / p[2] if p[2] else None for p in points.values()],
        ),
        ("Новые инциденты", "", [p[4] for p in points.values()]),
    ]:
        peak = max([1.0] + [v for v in values if v is not None])
        bars = [
            (
                max(start, origin + timedelta(seconds=i * step)),
                v,
                round(100 * (v or 0) / peak),
            )
            for i, v in zip(points, values)
        ]
        charts.append((label, unit, bars))
    result: dict[str, object] = dict(
        start=start,
        charts=charts,
        period=period,
        periods=PERIODS,
        checks=int(checks),
        count=int(count),
        uptime=round(ok * 100 / total, 2) if total else None,
        errors=round((total - ok) * 100 / total, 2) if total else None,
        ping=round(lat / ok, 1) if ok else None,
    )
    if node:
        samples = [
            a["elapsed_ms"]
            for attempts in Measurement.objects.filter(
                node=node, created__gte=start, created__lt=end
            ).values_list("attempts", flat=True)
            for a in attempts
            if a["elapsed_ms"] is not None
        ]
        if samples:
            result.update(
                low=min(samples),
                high=max(samples),
                median=median(samples),
                p95=round(quantiles(samples, n=100, method="inclusive")[94], 1)
                if len(samples) > 1
                else samples[0],
            )
        incidents = Incident.objects.filter(node=node, started__lt=end).exclude(
            ended__lt=start
        )
        result.update(
            downtime=timedelta(
                seconds=round(sum(c.downtime(start, end) for c in incidents))
            ),
            incidents=incidents[:100],
        )
    return result
