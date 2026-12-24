import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import requests

from .subscription import session


class ValidationError(ValueError):
    pass


@lru_cache
def _version(path, modified):
    return subprocess.check_output([path, "version"], timeout=5, text=True).split()[1]


def _cores():
    root = Path(os.getenv("XRAY_DIR", "cores"))
    candidates = sorted(root.glob("*/xray"))
    if path := shutil.which("xray"):
        candidates.insert(0, Path(path))
    result = {}
    for path in candidates:
        try:
            result[_version(path, path.stat().st_mtime_ns)] = path.resolve()
        except (OSError, IndexError, subprocess.SubprocessError):
            continue
    return result


@contextmanager
def _command(version, config):
    if not isinstance(config, dict):
        raise ValidationError("Нужен один объект JSON")
    binary = _cores().get(version)
    if not binary:
        raise ValidationError("Версия Xray недоступна")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        yield [binary, "run", "-config", path]


@contextmanager
def _running(version, config):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    inbound = {
        "listen": "127.0.0.1",
        "port": port,
        "protocol": "socks",
        "settings": {"auth": "noauth"},
    }
    for old in config.get("inbounds") or []:
        if old.get("protocol") == "socks":
            inbound.update({key: old[key] for key in ("tag", "sniffing") if key in old})
            break
    with _command(version, {**config, "inbounds": [inbound]}) as command:
        proc = subprocess.Popen(
            command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and proc.poll() is None:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.04)
            else:
                raise RuntimeError("Xray не запустился")
            yield f"socks5h://127.0.0.1:{port}"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def _attempt(proxy, url, timeout, number):
    start = time.monotonic()
    code = None
    error = ""
    try:
        with (
            session(proxy) as client,
            client.get(
                url, timeout=timeout, allow_redirects=False, stream=True
            ) as response,
        ):
            code = response.status_code
            if not 200 <= code < 300:
                error = f"HTTP {code}"
    except requests.RequestException as exc:
        error = type(exc).__name__
    elapsed = round((time.monotonic() - start) * 1000, 1)
    return dict(
        number=number,
        elapsed_ms=None if error else elapsed,
        status_code=code,
        error=error,
    )


class XrayValidator:
    def get_versions(self):
        return list(_cores())

    def validate_config(self, version, config):
        with _command(version, config) as command:
            if subprocess.run(
                [*command, "-test"], timeout=15, capture_output=True, check=False
            ).returncode:
                raise ValidationError("Xray отклонил конфигурацию")

    def check_connection(self, version, url, config, count=5, timeout=10):
        self.validate_config(version, config)
        with _running(version, config) as proxy:
            return [_attempt(proxy, url, timeout, n + 1) for n in range(count)]
