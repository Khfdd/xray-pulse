import copy
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from services.subscription import load
from services.xray import XrayValidator, ValidationError


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'[{"remarks":"A"}]' if self.path == "/" else b"{}")

    def log_message(self, *args):
        pass


class Services(unittest.TestCase):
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
        config["routing"] = {
            "rules": [{"type": "field", "network": "tcp", "outboundTag": "drop"}]
        }
        self.assertTrue(
            core.check_connection(version, self.url, config, 1, 1)[0]["error"]
        )
        config["inbounds"] = [{"protocol": "invalid", "port": 1234}]
        with self.assertRaises(ValidationError):
            core.check_connection(version, self.url, config, 1, 1)
