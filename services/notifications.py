from abc import ABC, abstractmethod
from string import Formatter

import requests

from .subscription import session

FIELDS = (
    "name",
    "position",
    "subscription",
    "status",
    "latency",
    "success",
    "total",
    "message",
)


class TemporaryFailure(Exception):
    pass


def render(template, values):
    for _, field, spec, conversion in Formatter().parse(template):
        if field is not None and (field not in FIELDS or spec or conversion):
            raise ValueError("Недопустимое поле шаблона")
    return template.format_map(values)


class BaseNotifier(ABC):
    def __init__(self, target, chat_id=""):
        self.target = target
        self.chat_id = chat_id

    @abstractmethod
    def send(self, proxy, type, msg, name, template, context):
        pass

    def _post(self, proxy, url, payload):
        try:
            with (
                session(proxy) as client,
                client.post(
                    url, json=payload, timeout=10, allow_redirects=False, stream=True
                ) as response,
            ):
                code = response.status_code
                if code >= 500 or code in (408, 429):
                    raise TemporaryFailure(f"HTTP {code}")
                if not 200 <= code < 300:
                    raise ValueError(f"HTTP {code}")
        except requests.RequestException as exc:
            raise TemporaryFailure(type(exc).__name__) from None


class Telegram(BaseNotifier):
    def send(self, proxy, type, msg, name, template, context):
        text = render(template, dict(context, status=type, message=msg, name=name))
        self._post(
            proxy,
            f"https://api.telegram.org/bot{self.target}/sendMessage",
            {"chat_id": self.chat_id, "text": text[:4096]},
        )


class Webhook(BaseNotifier):
    def send(self, proxy, type, msg, name, template, context):
        values = dict(context, status=type, message=msg, name=name)
        self._post(proxy, self.target, {**values, "text": render(template, values)})
