from django.contrib.auth.models import User
from django.test import Client, TestCase

from monitor.models import Cycle, Measurement, Proxy, Subscription
from monitor.sync import sync_nodes


class PanelTests(TestCase):
    def test_edit_while_running(self):
        from unittest.mock import patch

        from monitor.worker import claim, run_cycle
        from services.xray import XrayValidator

        self.client.force_login(self.admin)
        s = Subscription.objects.create(
            name="demo",
            url="https://example.org",
            version=XrayValidator().get_versions()[0],
        )
        first = claim()
        data = dict(
            name="edited",
            version=s.version,
            interval=2,
            count=2,
            timeout=2,
            threshold=500,
            test_url=s.test_url,
            enabled="on",
        )
        self.assertEqual(
            self.client.post(f"/subscriptions/{s.pk}/edit/", data).status_code, 302
        )
        self.assertIsNone(claim())
        with patch("monitor.worker.load", return_value=[]):
            run_cycle(first)
        self.assertEqual(claim().subscription.name, "edited")

    def setUp(self):
        self.admin = User.objects.create_superuser("admin")

    def test_access(self):
        self.assertEqual(self.client.get("/").status_code, 302)
        self.client.force_login(User.objects.create_user("reader"))
        self.assertIn(self.client.get("/").status_code, [302, 403])
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post("/proxies/new/").status_code, 403)

    def test_proxy_and_order(self):
        self.client.force_login(self.admin)
        data = dict(
            name="Test",
            scheme="socks5",
            host="localhost",
            port=1080,
            username="a",
            password="p-secret",
        )
        self.assertEqual(self.client.post("/proxies/new/", data).status_code, 302)
        proxy = Proxy.objects.get()
        edit = f"/proxies/{proxy.pk}/edit/"
        self.assertNotContains(self.client.get(edit), "p-secret")
        self.client.post(edit, dict(data, password="", port=1081))
        proxy.refresh_from_db()
        self.assertEqual(proxy.password, "p-secret")
        self.assertEqual(proxy.port, 1081)
        s = Subscription.objects.create(
            name="test", url="https://example.com", proxy=proxy, use_proxy=True
        )
        self.client.post(f"/proxies/{proxy.pk}/delete/")
        self.assertTrue(Proxy.objects.exists())
        nodes = sync_nodes(s, [{"remarks": "Zurich"}, {"remarks": "Amsterdam"}])
        cycle = Cycle.objects.create(subscription=s)
        for node in reversed(nodes):
            Measurement.objects.create(cycle=cycle, node=node, status="DOWN")
        html = self.client.get(f"/subscriptions/{s.pk}/").content.decode()
        self.assertLess(html.index("Zurich"), html.index("Amsterdam"))
        for path in [
            "/",
            "/channels/",
            "/subscriptions/",
            "/subscriptions/new/",
            "/channels/new/",
            "/proxies/",
            f"/nodes/{nodes[0].pk}/",
        ]:
            self.assertEqual(self.client.get(path).status_code, 200, path)
