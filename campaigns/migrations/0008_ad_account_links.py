"""Ad accounts become records of their own (SRS §4.2, FR-6.10; ROADMAP M9). Step 1 of 3.

The free-text ``ad_account_id`` is kept as ``legacy_ad_account`` until
0009 has copied it into ``adops.AdAccount``; 0010 removes it. Schema and
data changes are in separate migrations, because PostgreSQL refuses to alter
a table that still has pending trigger events in the same transaction.
"""

import django.db.models.deletion
from django.db import migrations, models

# Rows written earlier in the same transaction (tests, or one "migrate" run
# after a data step) leave deferred foreign-key checks queued, and ALTER
# TABLE refuses a table with checks pending. Running them first lets the
# schema changes go ahead (as in 0002).
_CHECK_CONSTRAINTS_NOW = "SET CONSTRAINTS ALL IMMEDIATE"


class Migration(migrations.Migration):

    dependencies = [
        ("adops", "0001_initial"),
        ("campaigns", "0007_campaign_pools"),
    ]

    operations = [
        migrations.RunSQL(_CHECK_CONSTRAINTS_NOW, _CHECK_CONSTRAINTS_NOW),
        migrations.RenameField("platformcampaign", "ad_account_id", "legacy_ad_account"),
        migrations.RenameField("campaignpool", "ad_account_id", "legacy_ad_account"),
        # A default, so that reversing 0010 can add the column back to existing rows.
        migrations.AlterField(
            model_name="platformcampaign",
            name="legacy_ad_account",
            field=models.CharField(blank=True, default="", max_length=40, verbose_name="ad account"),
        ),
        migrations.AlterField(
            model_name="campaignpool",
            name="legacy_ad_account",
            field=models.CharField(blank=True, default="", max_length=40, verbose_name="ad account"),
        ),
        migrations.AddField(
            model_name="platformcampaign",
            name="ad_account",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="platform_campaigns",
                to="adops.adaccount",
                verbose_name="ad account",
            ),
        ),
        migrations.AddField(
            model_name="campaignpool",
            name="ad_account",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="campaign_pools",
                to="adops.adaccount",
                verbose_name="ad account",
            ),
        ),
        migrations.AddField(
            model_name="platformcampaign",
            name="halted_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="halted at"),
        ),
        migrations.AddField(
            model_name="campaignpool",
            name="halted_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="halted at"),
        ),
    ]
