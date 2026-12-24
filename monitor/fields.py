import base64
import hashlib

from cryptography.fernet import Fernet
from django.conf import settings
from django.db import models

cipher = Fernet(
    base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode()).digest())
)


class Secret(models.TextField):
    def from_db_value(self, value, expression, connection):
        return cipher.decrypt(value.encode()).decode() if value else value

    def get_prep_value(self, value):
        return cipher.encrypt(value.encode()).decode() if value else value
