import json
import os
import runpy
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ENV = {
    "SECRET_KEY": "test-key",
    "POSTGRES_PASSWORD": "test-password",
    "ADMIN_PASSWORD": "test-admin",
    "DOMAIN": "pulse.example.org",
}


class DeploymentTests(unittest.TestCase):
    def test_https_settings(self) -> None:
        with patch.dict(os.environ, ENV, clear=True):
            settings = runpy.run_path(str(ROOT / "config/settings.py"))
        self.assertCountEqual(
            settings["ALLOWED_HOSTS"], ["pulse.example.org", "127.0.0.1", "localhost"]
        )
        self.assertTrue(settings.get("SESSION_COOKIE_SECURE"))
        self.assertTrue(settings.get("CSRF_COOKIE_SECURE"))

    @unittest.skipUnless(shutil.which("docker"), "Requires Docker Compose")
    def test_compose_defaults_and_database(self) -> None:
        database = {
            "POSTGRES_USER": "pulse",
            "POSTGRES_DB": "history",
            "POSTGRES_PORT": "5433",
        }
        raw = subprocess.check_output(
            [
                "docker",
                "compose",
                "--env-file",
                os.devnull,
                "-f",
                "compose.yaml",
                "config",
                "--format",
                "json",
            ],
            cwd=ROOT,
            env={"PATH": os.environ["PATH"], **ENV, **database},
        )
        services = json.loads(raw)["services"]
        web = services["web"]
        (port,) = web["ports"]
        self.assertEqual(port.get("host_ip"), "127.0.0.1")
        self.assertEqual(port["published"], "8080")
        self.assertEqual(web["environment"]["DOMAIN"], ENV["DOMAIN"])
        self.assertEqual(web["environment"]["FORWARDED_ALLOW_IPS"], "*")
        for service in ("web", "worker", "db"):
            env = services[service]["environment"]
            self.assertEqual(env["POSTGRES_DB"], "history")
            self.assertEqual(env["POSTGRES_USER"], "pulse")
            self.assertEqual(
                env["PGPORT" if service == "db" else "POSTGRES_PORT"], "5433"
            )
