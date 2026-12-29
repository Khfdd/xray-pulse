import json
import re
from itertools import zip_longest
from typing import cast
from urllib.parse import unquote, urlsplit

from django import forms
from django.conf import settings
from django.core.validators import URLValidator
from django.http import QueryDict
from django.utils.crypto import constant_time_compare

from services.notifications import FIELDS, Telegram, render
from services.xray import XrayValidator

from .models import Channel, Proxy, Subscription

http_url = URLValidator(schemes=["http", "https"])


class LoginForm(forms.Form):
    username = forms.CharField(
        label="Логин",
        strip=False,
        widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": True}),
    )
    password = forms.CharField(
        label="Пароль",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    def clean(self) -> dict[str, object]:
        data = super().clean()
        username_ok = constant_time_compare(
            data.get("username", ""), settings.ADMIN_USERNAME
        )
        password_ok = constant_time_compare(
            data.get("password", ""), settings.ADMIN_PASSWORD
        )
        if not (
            settings.ADMIN_USERNAME
            and settings.ADMIN_PASSWORD
            and username_ok
            and password_ok
        ):
            raise forms.ValidationError("Неверный логин или пароль")
        return data


class SecretForm(forms.ModelForm):
    secrets = ()

    def __init__(
        self, data: QueryDict | None = None, *, instance: Proxy | None = None
    ) -> None:
        super().__init__(data, instance=instance)
        for field in self.secrets:
            item = self.fields[field]
            item.widget = forms.PasswordInput(attrs={"autocomplete": "new-password"})
            if self.instance.pk:
                item.required = False
                item.widget.attrs["placeholder"] = "Оставьте пустым, чтобы сохранить"

    def clean(self) -> dict[str, object]:
        data = super().clean()
        if self.instance.pk:
            for key in self.secrets:
                if key in data and not data[key]:
                    data[key] = getattr(self.instance, key)
        return data


class ProxyForm(SecretForm):
    secrets = ("password",)

    class Meta:
        model = Proxy
        fields = ["name", "scheme", "host", "port", "username", "password"]

    def clean_host(self) -> str:
        host = self.cleaned_data["host"].strip("[]")
        if not host or any(c in host for c in "/@?# "):
            raise forms.ValidationError("Укажите IP или домен без протокола и порта")
        return host


class ChannelForm(forms.ModelForm):
    bot_token = forms.CharField(
        label="Токен бота",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    webhook_url = forms.CharField(
        label="URL webhook",
        required=False,
        widget=forms.URLInput(attrs={"placeholder": "https://example.com/events"}),
        validators=[http_url],
    )

    class Meta:
        model = Channel
        fields = [
            "name",
            "kind",
            "bot_token",
            "chat_id",
            "topic_id",
            "api_url",
            "webhook_url",
            "proxy",
            "template",
            "enabled",
        ]
        help_texts = {
            "chat_id": "Для супергруппы укажите полный ID, например -1001234567890.",
            "topic_id": "Номер темы. Для отправки без темы оставьте пустым.",
            "api_url": "Базовый URL без токена и метода. Указывайте только доверенный сервер: он получит токен бота.",
            "template": " · ".join("{" + f + "}" for f in FIELDS),
        }
        widgets = {
            "template": forms.Textarea(attrs={"rows": 4}),
            "api_url": forms.URLInput(attrs={"placeholder": Telegram.DEFAULT_API_URL}),
            "topic_id": forms.NumberInput(attrs={"min": 1}),
        }

    def __init__(
        self, data: QueryDict | None = None, *, instance: Channel | None = None
    ) -> None:
        super().__init__(data, instance=instance)
        cast(
            forms.ModelChoiceField, self.fields["proxy"]
        ).empty_label = "Не использовать"
        self.fields["kind"].initial = "telegram"
        if self.instance.pk:
            if self.instance.kind == "webhook":
                self.initial["webhook_url"] = self.instance.target
            else:
                self.fields["bot_token"].widget.attrs["placeholder"] = (
                    "Оставьте пустым, чтобы сохранить"
                )
        kind = (
            self.data.get("kind")
            if self.is_bound
            else self.initial.get("kind", "telegram")
        )
        for field in ("bot_token", "chat_id", "topic_id", "api_url", "webhook_url"):
            self.fields[field].disabled = (field == "webhook_url") != (
                kind == "webhook"
            )

    def clean_api_url(self) -> str:
        url = self.cleaned_data["api_url"]
        if not url:
            return ""
        try:
            parts = urlsplit(url)
            if re.search(
                r"/(?:(?:bot)?\d+:|sendMessage(?:/|$))", unquote(parts.path), re.I
            ):
                raise forms.ValidationError("Укажите базовый URL без токена и метода")
            host = parts.hostname
            if (
                not host
                or parts.username is not None
                or any(c in url for c in "?#\\")
                or parts.port == 0
            ):
                raise ValueError
            # URLValidator expects a domain; allow single-label Docker service names.
            if re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", host):
                http_url(parts._replace(netloc=f"{host}.internal").geturl())
            else:
                http_url(url)
        except ValueError:
            raise forms.ValidationError(
                "Укажите базовый HTTP(S) URL без авторизации, параметров и фрагмента"
            )
        return url.rstrip("/")

    def clean_template(self) -> str:
        template = self.cleaned_data["template"]
        try:
            render(template, dict.fromkeys(FIELDS, ""))
        except ValueError:
            raise forms.ValidationError("Проверьте поля и фигурные скобки шаблона")
        return template

    def clean(self) -> dict[str, object]:
        data = super().clean()
        if data.get("kind") == "telegram":
            if token := data.get("bot_token"):
                self.instance.target = token
            elif not self.instance.pk or self.instance.kind != "telegram":
                self.add_error("bot_token", "Укажите токен бота")
            elif "api_url" in data and (
                data["api_url"] or Telegram.DEFAULT_API_URL
            ) != (self.instance.api_url or Telegram.DEFAULT_API_URL):
                self.add_error(
                    "bot_token", "При смене адреса API введите токен повторно"
                )
            if not data.get("chat_id"):
                self.add_error("chat_id", "Укажите Chat ID")
        elif data.get("kind") == "webhook":
            data["chat_id"] = ""
            data["topic_id"] = None
            data["api_url"] = ""
            if data.get("webhook_url"):
                self.instance.target = data["webhook_url"]
            elif "webhook_url" not in self.errors:
                self.add_error("webhook_url", "Укажите URL webhook")
        return data


class SubscriptionForm(forms.ModelForm):
    url = forms.CharField(
        label="URL подписки",
        widget=forms.URLInput(
            attrs={"placeholder": "https://example.com/subscription"}
        ),
        validators=[http_url],
    )
    headers = forms.Field(label="HTTP-заголовки", required=False)
    version = forms.ChoiceField(label="Версия Xray")

    class Meta:
        model = Subscription
        fields = [
            "name",
            "version",
            "url",
            "headers",
            "proxy",
            "test_url",
            "interval",
            "count",
            "timeout",
            "threshold",
            "channels",
            "enabled",
        ]
        help_texts = {
            "test_url": "Используются исходные правила routing, включая direct.",
        }
        widgets = {"channels": forms.CheckboxSelectMultiple}

    def __init__(
        self, data: QueryDict | None = None, *, instance: Subscription | None = None
    ) -> None:
        super().__init__(data, instance=instance)
        cast(
            forms.ModelChoiceField, self.fields["proxy"]
        ).empty_label = "Не использовать"
        if data is not None:
            self.header_rows = list(
                zip_longest(
                    data.getlist("header_name"),
                    data.getlist("header_value"),
                    fillvalue="",
                )
            )
        else:
            self.header_rows = list(json.loads(self.instance.headers or "{}").items())
        if not self.header_rows:
            self.header_rows = [("", "")]
        versions = XrayValidator().get_versions()
        cast(forms.ChoiceField, self.fields["version"]).choices = [
            (v, v) for v in versions
        ]
        if not versions:
            self.fields[
                "version"
            ].help_text = "Ядро не найдено. Поместите файл в xray-bins/<версия>/xray и пересоберите образ."

    def clean_test_url(self) -> str:
        url = self.cleaned_data["test_url"]
        http_url(url)
        return url

    def clean_headers(self) -> str:
        headers = {}
        seen = set()
        for i, (raw_name, raw_value) in enumerate(self.header_rows, 1):
            name, value = raw_name.strip(), raw_value.strip()
            if not name and not value:
                continue
            if (
                not re.fullmatch(r"[a-zA-Z0-9!#$%&'*+.^_`|~-]+", name)
                or not value
                or re.search(r"[\r\n\x00]", value)
            ):
                raise forms.ValidationError(
                    f"Строка {i}: проверьте имя и значение заголовка"
                )
            if name.lower() in seen:
                raise forms.ValidationError(f"Строка {i}: заголовок {name} уже указан")
            seen.add(name.lower())
            headers[name] = value
        return json.dumps(headers, ensure_ascii=False)
