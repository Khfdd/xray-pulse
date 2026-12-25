from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.utils.timezone import now

from monitor.events import deliver_pending, event
from monitor.models import Channel, Cycle, Delivery, Subscription
from monitor.worker import claim, classify, enqueue, run_cycle
from services.notifications import TemporaryFailure


class WorkerTests(TestCase):
    def claim_required(self) -> Cycle:
        cycle = claim()
        if cycle is None:
            self.fail("Ожидался новый цикл проверки")
        return cycle

    def setUp(self) -> None:
        self.s = Subscription.objects.create(name="demo", url="https://example.org")
        for kind in ("webhook", "telegram"):
            self.s.channels.add(
                Channel.objects.create(kind=kind, name=kind, target="dummy")
            )

    def test_threshold(self) -> None:
        for samples, status in [
            ([1000] * 5, "UP"),
            ([1001] * 5, "DEGRADED"),
            ([1, None], "DEGRADED"),
            ([None], "DOWN"),
            ([], "ERROR"),
        ]:
            self.assertEqual(classify(samples, 1000), status)

    def test_lease(self) -> None:
        first = self.claim_required()
        self.assertIsNone(claim())
        self.assertFalse(enqueue(self.s))
        Subscription.objects.update(lease=now() - timedelta(seconds=1))
        self.assertNotEqual(first.pk, self.claim_required().pk)

    def test_superseded_retry(self) -> None:
        event(self.s, "ERROR", "failed")
        Delivery.objects.update(tries=1, due=now() + timedelta(minutes=1))
        event(self.s, "UP", "back")
        self.assertFalse(
            Delivery.objects.filter(context__status="ERROR", due__isnull=False).exists()
        )

    @patch(
        "monitor.worker.load",
        side_effect=[[{"remarks": "A"}], ValueError(), [{"remarks": "A"}]],
    )
    @patch(
        "monitor.worker.XrayValidator.check_connection",
        side_effect=[[{"elapsed_ms": None, "error": "timeout"}]] * 2
        + [[{"elapsed_ms": 10, "error": ""}]],
    )
    def test_stale_recovery_and_retry(self, check: MagicMock, load: MagicMock) -> None:
        run_cycle(self.claim_required())
        self.assertEqual(Delivery.objects.count(), 2)
        with (
            patch("services.notifications.Telegram.send") as telegram,
            patch(
                "services.notifications.Webhook.send",
                side_effect=[TemporaryFailure(), None],
            ),
        ):
            deliver_pending()
            Delivery.objects.filter(due__isnull=False).update(due=now())
            deliver_pending()
            self.assertEqual(telegram.call_count, 1)
            self.assertFalse(Delivery.objects.filter(due__isnull=False).exists())
        enqueue(self.s)
        run_cycle(self.claim_required())
        self.s.refresh_from_db()
        self.assertTrue(self.s.stale)
        self.assertEqual(self.s.nodes.get().measurements.count(), 2)
        self.assertEqual(Delivery.objects.count(), 4)
        enqueue(self.s)
        run_cycle(self.claim_required())
        self.assertEqual(self.s.nodes.get().status, "UP")
        self.assertEqual(Delivery.objects.count(), 8)
