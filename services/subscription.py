import json

import pycurl
import requests


def session(proxy=None):
    client = requests.Session()
    client.trust_env = False
    if proxy:
        proxy = proxy.replace("socks5://", "socks5h://", 1)
        client.proxies = {"http": proxy, "https": proxy}
    return client


def load(url, headers=None, proxy=None, timeout=30):
    data = bytearray()

    def receive(chunk):
        if len(data) + len(chunk) > 10 * 1024**2:
            return 0
        data.extend(chunk)
        return len(chunk)

    with pycurl.Curl() as curl:
        curl.setopt(pycurl.URL, requests.utils.requote_uri(url))
        curl.setopt(pycurl.PROTOCOLS, pycurl.PROTO_HTTP | pycurl.PROTO_HTTPS)
        curl.setopt(pycurl.CAINFO, requests.certs.where())
        curl.setopt(pycurl.TIMEOUT_MS, max(1, int(timeout * 1000)))
        curl.setopt(pycurl.PROXY, (proxy or "").replace("socks5://", "socks5h://", 1))
        curl.setopt(pycurl.NOPROXY, "")
        curl.setopt(
            pycurl.HTTPHEADER,
            [f"{k}: {v}".encode() for k, v in (headers or {}).items()],
        )
        curl.setopt(pycurl.ACCEPT_ENCODING, "")
        curl.setopt(pycurl.FOLLOWLOCATION, True)
        curl.setopt(pycurl.MAXREDIRS, 5)
        curl.setopt(pycurl.WRITEFUNCTION, receive)
        try:
            curl.perform()
        except pycurl.error as exc:
            if exc.args[0] == pycurl.E_OPERATION_TIMEDOUT:
                raise TimeoutError("Таймаут загрузки") from None
            raise
        if not 200 <= curl.getinfo(pycurl.RESPONSE_CODE) < 300:
            raise ValueError("Ошибка HTTP")
    configs = json.loads(data)
    if not isinstance(configs, list) or not all(isinstance(c, dict) for c in configs):
        raise ValueError("Ожидается массив конфигураций")
    return configs
