import json
import socket
import subprocess
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import TypedDict

import requests

from .subscription import Config, session


class Attempt(TypedDict):
    number: int
    elapsed_ms: float | None
    status_code: int | None
    error: str


class ValidationError(ValueError):
    pass


@lru_cache
def _version(path: Path, modified: int) -> str:
    return subprocess.check_output([path, "version"], timeout=5, text=True).split()[1]


BIN_DIR = Path(__file__).resolve().parents[1] / "xray-bins"


def _cores() -> dict[str, Path]:
    candidates = sorted(BIN_DIR.glob("*/xray"))
    result = {}
    for path in candidates:
        try:
            result[_version(path, path.stat().st_mtime_ns)] = path.resolve()
        except (OSError, IndexError, subprocess.SubprocessError):
            continue
    return result


@contextmanager
def _command(version: str, config: Config) -> Generator[list[str | Path], None, None]:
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
def _running(version: str, config: Config) -> Generator[str, None, None]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    inbound = {
        "listen": "127.0.0.1",
        "port": port,
        "protocol": "socks",
        "settings": {"auth": "noauth"},
    }
    inbounds = config.get("inbounds")
    for old in inbounds if isinstance(inbounds, list) else []:
        if isinstance(old, dict) and old.get("protocol") == "socks":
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


def _attempt(proxy: str, url: str, timeout: float, number: int) -> Attempt:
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
    def get_versions(self) -> list[str]:
        return list(_cores())

    def validate_config(self, version: str, config: Config) -> None:
        with _command(version, config) as command:
            if subprocess.run(
                [*command, "-test"], timeout=15, capture_output=True, check=False
            ).returncode:
                raise ValidationError("Xray отклонил конфигурацию")

    def check_connection(
        self,
        version: str,
        url: str,
        config: Config,
        count: int = 5,
        timeout: float = 10,
    ) -> list[Attempt]:
        self.validate_config(version, config)
        return self.probe(version, url, config, count, timeout)

    def probe(
        self, version: str, url: str, config: Config, count: int, timeout: float
    ) -> list[Attempt]:
        with _running(version, config) as proxy:
            return [_attempt(proxy, url, timeout, n + 1) for n in range(count)]
