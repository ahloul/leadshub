"""The ad set ID and ad account now live on ``PlatformCampaign`` (ROADMAP Q30).

A migration of its own, so the copy in 0004 is committed before the columns
go (PostgreSQL refuses to alter a table with rows changed in the same
transaction: "pending trigger events").
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [("campaigns", "0004_platform_campaigns")]

    operations = [
        migrations.RemoveField(model_name="campaign", name="external_id"),
        migrations.RemoveField(model_name="campaign", name="platform_data"),
    ]
