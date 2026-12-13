"""Copy each free-text ad account into ``adops.AdAccount`` (ROADMAP M9). Step 2 of 3.

One account per channel and ID, healthy, with no Business Manager: staff set
it in the admin (Meta accounts need one). Reversing copies the IDs back.
"""

from django.db import migrations

# Run the deferred foreign-key checks on both sides of the data step, so the
# schema changes in 0010 (and 0008, backwards) can alter the tables.
_CHECK_CONSTRAINTS_NOW = "SET CONSTRAINTS ALL IMMEDIATE"


def copy_accounts(apps, schema_editor):
    AdAccount = apps.get_model("adops", "AdAccount")
    accounts = {}
    for model_name in ("PlatformCampaign", "CampaignPool"):
        Model = apps.get_model("campaigns", model_name)
        for row in Model.objects.filter(ad_account__isnull=True):
            key = (row.channel, (row.legacy_ad_account or "").strip() or "unknown")
            if key not in accounts:
                accounts[key], _ = AdAccount.objects.get_or_create(channel=key[0], external_id=key[1])
            row.ad_account = accounts[key]
            row.save(update_fields=["ad_account"])


def copy_back(apps, schema_editor):
    for model_name in ("PlatformCampaign", "CampaignPool"):
        Model = apps.get_model("campaigns", model_name)
        for row in Model.objects.select_related("ad_account"):
            row.legacy_ad_account = row.ad_account.external_id if row.ad_account_id else ""
            row.save(update_fields=["legacy_ad_account"])


class Migration(migrations.Migration):

    dependencies = [
        ("campaigns", "0008_ad_account_links"),
    ]

    operations = [
        migrations.RunSQL(_CHECK_CONSTRAINTS_NOW, _CHECK_CONSTRAINTS_NOW),
        migrations.RunPython(copy_accounts, copy_back),
        migrations.RunSQL(_CHECK_CONSTRAINTS_NOW, _CHECK_CONSTRAINTS_NOW),
    ]
