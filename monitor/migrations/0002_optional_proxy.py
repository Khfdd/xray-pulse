from django.db import migrations


def preserve_direct(apps, schema_editor):
    subscription = apps.get_model("monitor", "Subscription")
    subscription.objects.filter(use_proxy=False, proxy__isnull=False).update(proxy=None)


def restore_switch(apps, schema_editor):
    subscription = apps.get_model("monitor", "Subscription")
    subscription.objects.filter(proxy__isnull=False).update(use_proxy=True)


class Migration(migrations.Migration):
    dependencies = [("monitor", "0001_initial")]
    operations = [
        migrations.RunPython(preserve_direct, restore_switch),
        migrations.RemoveField(model_name="subscription", name="use_proxy"),
    ]
