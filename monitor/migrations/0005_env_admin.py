from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("monitor", "0004_history")]
    operations = [
        migrations.AddField(
            model_name="subscription",
            name="favorite",
            field=models.BooleanField(default=False),
        ),
        # Older installations have the original 0003 user relation; fresh ones
        # no longer install django.contrib.auth or create that join table.
        migrations.RunSQL("""
            DO $$
            BEGIN
                IF to_regclass('monitor_subscription_favorites') IS NOT NULL THEN
                    UPDATE monitor_subscription SET favorite = TRUE
                    WHERE id IN (SELECT subscription_id FROM monitor_subscription_favorites);
                    DROP TABLE monitor_subscription_favorites;
                END IF;
                IF to_regclass('auth_user') IS NOT NULL THEN
                    UPDATE auth_user SET password = '!', is_active = FALSE;
                END IF;
            END $$;
        """),
    ]
