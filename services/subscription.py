import json
import time

import requests


def session(proxy=None):
    client = requests.Session()
    client.trust_env = False
    if proxy:
        proxy = proxy.replace("socks5://", "socks5h://", 1)
        client.proxies = {"http": proxy, "https": proxy}
    return client


def load(url, headers=None, proxy=None):
    deadline = time.monotonic() + 30
    data = bytearray()
    with (
        session(proxy) as client,
        client.get(url, headers=headers, timeout=30, stream=True) as response,
    ):
        response.raise_for_status()
        for chunk in response.iter_content(16384):
            data.extend(chunk)
            if len(data) > 10 * 1024**2 or time.monotonic() > deadline:
                raise ValueError("Превышен лимит загрузки")
    configs = json.loads(data)
    if not isinstance(configs, list) or not all(isinstance(c, dict) for c in configs):
        raise ValueError("Ожидается массив конфигураций")
    return configs
