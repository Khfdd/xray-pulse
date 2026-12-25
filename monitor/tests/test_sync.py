from django.db import connection
from django.test import TestCase

from monitor.models import Subscription
from monitor.sync import sync_nodes
from services.subscription import Config


class SyncTests(TestCase):
    def test_duplicates_and_renames(self) -> None:
        s = Subscription.objects.create(name="test", url="https://example.org/secret")
        a: Config = dict(remarks="🇩🇪", id=1)
        b: Config = dict(remarks="🇩🇪", id=2)
        first, second, third = sync_nodes(s, [a, b, a])
        self.assertNotEqual(first.pk, third.pk)
        self.assertEqual(sync_nodes(s, [b, a, a]), [first, second, third])
        first.refresh_from_db()
        self.assertEqual(first.config, b)
        renamed = sync_nodes(s, [dict(b, remarks="new")])[0]
        self.assertNotIn(renamed, [first, second, third])
        self.assertEqual(sync_nodes(s, [dict(remarks="new", id=3)]), [renamed])
        with connection.cursor() as cur:
            cur.execute("select url from monitor_subscription")
            self.assertNotIn("secret", cur.fetchone()[0])
        sync_nodes(s, [])
        self.assertFalse(s.nodes.filter(active=True).exists())
