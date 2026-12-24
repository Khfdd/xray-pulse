import copy
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from services.subscription import load
from services.xray import ValidationError, XrayValidator


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        if self.path == "/slow":
            time.sleep(0.6)
            return
        self.wfile.write(b'[{"remarks":"A"}]' if self.path == "/" else b"{}")

    def log_message(self, *args):
        pass


class Services(unittest.TestCase):
    def test_no_system_core(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        with TemporaryDirectory() as empty, patch("services.xray.BIN_DIR", Path(empty)):
            self.assertEqual(XrayValidator().get_versions(), [])

    def setUp(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}/"

    def test_subscription(self):
        self.assertEqual(load(self.url), [{"remarks": "A"}])
        with self.assertRaises(ValueError):
            load(self.url + "invalid")

    def test_real_routes(self):
        core = XrayValidator()
        version = core.get_versions()[0]
        config = {
            "outbounds": [
                {"protocol": "freedom"},
                {"protocol": "blackhole", "tag": "drop"},
            ]
        }
        before = copy.deepcopy(config)
        results = core.check_connection(version, self.url, config)
        self.assertEqual([r["status_code"] for r in results], [200] * 5)
        self.assertEqual(config, before)
        config["inbounds"] = [
            {
                "protocol": "socks",
                "tag": "entry",
                "port": 1080,
                "sniffing": {"enabled": True, "destOverride": ["http"]},
            }
        ]
        config["routing"] = {
            "rules": [
                {
                    "type": "field",
                    "protocol": ["http"],
                    "inboundTag": ["entry"],
                    "outboundTag": "drop",
                }
            ]
        }
        self.assertTrue(
            core.check_connection(version, self.url, config, 1, 1)[0]["error"]
        )
        config["routing"] = {
            "rules": [{"type": "field", "network": "tcp", "outboundTag": "drop"}]
        }
        self.assertTrue(
            core.check_connection(version, self.url, config, 1, 1)[0]["error"]
        )
        config["inbounds"] = [{"protocol": "invalid", "port": 1234}]
        with self.assertRaises(ValidationError):
            core.check_connection(version, self.url, config, 1, 1)

    def test_deadline(self):
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            load(self.url + "slow", timeout=0.1)
        self.assertLess(time.monotonic() - started, 0.5)
