import json

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core.validators import URLValidator

from services.notifications import FIELDS, render
from services.xray import XrayValidator

from .models import Channel, Proxy, Subscription

http_url = URLValidator(schemes=["http", "https"])


class LoginForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.is_superuser:
            raise forms.ValidationError("Доступ только для администратора")


class SecretForm(forms.ModelForm):
    secrets = ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.secrets:
            item = self.fields[field]
            item.widget = forms.PasswordInput(attrs={"autocomplete": "new-password"})
            if self.instance.pk:
                item.required = False
                item.widget.attrs["placeholder"] = "Оставьте пустым, чтобы сохранить"

    def clean(self):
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

    def clean_host(self):
        host = self.cleaned_data["host"].strip("[]")
        if not host or any(c in host for c in "/@?# "):
            raise forms.ValidationError("Укажите IP или домен без протокола и порта")
        return host


class ChannelForm(SecretForm):
    secrets = ("target",)

    class Meta:
        model = Channel
        fields = ["name", "kind", "target", "chat_id", "proxy", "template", "enabled"]
        help_texts = {"template": " · ".join("{" + f + "}" for f in FIELDS)}
        widgets = {"template": forms.Textarea(attrs={"rows": 4})}

    def clean_template(self):
        template = self.cleaned_data["template"]
        try:
            render(template, dict.fromkeys(FIELDS, ""))
        except ValueError:
            raise forms.ValidationError("Проверьте поля и фигурные скобки шаблона")
        return template

    def clean(self):
        data = super().clean()
        if data.get("kind") == "telegram":
            if not data.get("chat_id"):
                self.add_error("chat_id", "Укажите Chat ID")
        elif data.get("target"):
            http_url(data["target"])
        return data


class SubscriptionForm(SecretForm):
    secrets = ("url", "headers")
    version = forms.ChoiceField(label="Версия Xray")

    class Meta:
        model = Subscription
        fields = [
            "name",
            "version",
            "url",
            "headers",
            "proxy",
            "use_proxy",
            "test_url",
            "interval",
            "count",
            "timeout",
            "threshold",
            "channels",
            "enabled",
        ]
        help_texts = {
            "headers": 'Например: {"User-Agent":"Xray"}. Для сброса — {}.',
            "test_url": "Используются исходные правила routing, включая direct.",
        }
        widgets = {"channels": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        versions = XrayValidator().get_versions()
        self.fields["version"].choices = [(v, v) for v in versions]
        if not versions:
            self.fields[
                "version"
            ].help_text = (
                "Ядро не найдено. Поместите исполняемый файл в cores/<версия>/xray."
            )

    def clean(self):
        data = super().clean()
        if data.get("use_proxy") and not data.get("proxy"):
            self.add_error("proxy", "Выберите прокси загрузки")
        for key in ("url", "test_url"):
            if data.get(key):
                http_url(data[key])
        try:
            headers = json.loads(data.get("headers") or "{}")
            if not isinstance(headers, dict) or not all(
                isinstance(v, str) for v in headers.values()
            ):
                raise ValueError
            data["headers"] = json.dumps(headers)
        except ValueError:
            self.add_error("headers", "Укажите JSON-объект со строковыми значениями")
        return data
