import json

from django.contrib.auth.models import User
from django.test import Client, TestCase

from monitor.models import Channel, Cycle, Measurement, Proxy, Subscription
from monitor.sync import sync_nodes
from services.xray import XrayValidator


class PanelTests(TestCase):
    def test_header_pairs_and_optional_proxy(self) -> None:
        self.client.force_login(self.admin)
        proxy = Proxy.objects.create(
            name="Local", scheme="http", host="localhost", port=8080
        )
        data = dict(
            name="Test",
            url="https://example.org/sub",
            version=XrayValidator().get_versions()[0],
            test_url="https://example.org",
            count=5,
            timeout=10,
            interval=2,
            threshold=1000,
            header_name=["User-Agent", "X-Test"],
            header_value=["Pulse", "1:2"],
            proxy=proxy.pk,
        )
        self.assertEqual(self.client.post("/subscriptions/new/", data).status_code, 302)
        s = Subscription.objects.get()
        self.assertEqual(s.proxy, proxy)
        self.assertEqual(
            json.loads(s.headers), {"User-Agent": "Pulse", "X-Test": "1:2"}
        )
        edit = f"/subscriptions/{s.pk}/edit/"
        self.assertContains(self.client.get(edit), "1:2")
        self.assertEqual(
            self.client.post(
                edit, dict(data, proxy="", header_name=[""], header_value=[""])
            ).status_code,
            302,
        )
        s.refresh_from_db()
        self.assertIsNone(s.proxy)
        self.assertEqual(json.loads(s.headers), {})

    def test_channel_switch(self) -> None:
        self.client.force_login(self.admin)
        data = dict(
            name="Alerts",
            kind="telegram",
            bot_token="123:token",
            chat_id="42",
            template="{name}",
        )
        self.assertEqual(self.client.post("/channels/new/", data).status_code, 302)
        channel = Channel.objects.get()
        self.assertEqual(channel.target, "123:token")
        edit = f"/channels/{channel.pk}/edit/"
        self.assertEqual(
            self.client.post(
                edit, dict(data, kind="webhook", webhook_url="https://example.com/hook")
            ).status_code,
            302,
        )
        channel.refresh_from_db()
        self.assertEqual(
            (channel.target, channel.chat_id), ("https://example.com/hook", "")
        )

    def test_edit_while_running(self) -> None:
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
        assert first is not None
        data = dict(
            name="edited",
            url=s.url,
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
        next_cycle = claim()
        assert next_cycle is not None
        self.assertEqual(next_cycle.subscription.name, "edited")

    def setUp(self) -> None:
        self.admin = User.objects.create_superuser(
            "admin", email="admin@example.org", password=None
        )

    def test_access(self) -> None:
        self.assertEqual(self.client.get("/").status_code, 302)
        self.client.force_login(User.objects.create_user("reader"))
        self.assertIn(self.client.get("/").status_code, [302, 403])
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post("/proxies/new/").status_code, 403)

    def test_proxy_and_order(self) -> None:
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
            name="test", url="https://example.com", proxy=proxy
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
