from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor


def preserve_direct(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    subscription = apps.get_model("monitor", "Subscription")
    subscription.objects.filter(use_proxy=False, proxy__isnull=False).update(proxy=None)


def restore_switch(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    subscription = apps.get_model("monitor", "Subscription")
    subscription.objects.filter(proxy__isnull=False).update(use_proxy=True)


class Migration(migrations.Migration):
    dependencies = [("monitor", "0001_initial")]
    operations = [
        migrations.RunPython(preserve_direct, restore_switch),
        migrations.RemoveField(model_name="subscription", name="use_proxy"),
    ]
