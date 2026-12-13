"""The campaign a media buyer creates from a broker's request (ROADMAP Q30, decided 2026-12-12).

Creates ``PlatformCampaign`` and copies into it what "Mark deployed" kept on
each request (``Campaign.external_id`` and ``platform_data``), with the
buyer and time from its review task. The old fields are removed in the next
migration, so the copy is committed first. Going back copies them back.
"""

from decimal import ROUND_DOWN, Decimal

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


def _cap(budget):
    # campaigns.pricing.platform_cap, as it is today (ROADMAP Q2).
    if budget is None:
        return None
    return (Decimal(budget) / Decimal("1.16")).quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def copy_to_records(apps, schema_editor):
    Campaign = apps.get_model("campaigns", "Campaign")
    PlatformCampaign = apps.get_model("campaigns", "PlatformCampaign")
    ReviewTask = apps.get_model("reviews", "ReviewTask")
    for campaign in Campaign.objects.exclude(external_id="").order_by("pk"):
        task = (
            ReviewTask.objects.filter(campaign_id=campaign.pk, deployed_at__isnull=False)
            .order_by("-deployed_at")
            .first()
        )
        data = campaign.platform_data or {}
        PlatformCampaign.objects.create(
            request_id=campaign.pk,
            channel=campaign.channel,
            ad_account_id=str(data.get("ad_account_id", ""))[:40],
            external_id=campaign.external_id[:40],
            budget_kind=campaign.budget_kind,
            budget_cap_usd=_cap(campaign.budget_usd),
            created_by_id=task.deployed_by_id if task else None,
            created_at=task.deployed_at if task else campaign.updated_at,
        )


def copy_back(apps, schema_editor):
    Campaign = apps.get_model("campaigns", "Campaign")
    PlatformCampaign = apps.get_model("campaigns", "PlatformCampaign")
    for record in PlatformCampaign.objects.all():
        Campaign.objects.filter(pk=record.request_id).update(
            external_id=record.external_id,
            platform_data={"adset_id": record.external_id, "ad_account_id": record.ad_account_id},
        )


class Migration(migrations.Migration):

    dependencies = [
        ("campaigns", "0003_connected_account_permissions"),
        ("reviews", "0002_tasks_for_waiting_campaigns"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="campaign",
            options={
                "ordering": ["-created_at", "-pk"],
                "verbose_name": "campaign request",
                "verbose_name_plural": "campaign requests",
            },
        ),
        migrations.CreateModel(
            name="PlatformCampaign",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("channel", models.CharField(choices=[("meta", "Meta: Facebook and Instagram"), ("google", "Google: Search and YouTube")], max_length=10, verbose_name="channel")),
                ("ad_account_id", models.CharField(max_length=40, verbose_name="ad account")),
                ("external_id", models.CharField(help_text="The Meta ad set ID, or the Google Ads campaign ID.", max_length=40, verbose_name="routing ID")),
                ("network_campaign_id", models.CharField(blank=True, max_length=40, verbose_name="Meta campaign ID")),
                ("budget_kind", models.CharField(choices=[("daily", "Daily budget"), ("lifetime", "Total budget")], max_length=10, verbose_name="budget type")),
                ("budget_cap_usd", models.DecimalField(blank=True, decimal_places=2, help_text="The request's budget ÷ 1.16: the most the network may spend (ROADMAP Q2).", max_digits=10, null=True, verbose_name="ad spend cap (USD)")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now, verbose_name="created at")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL, verbose_name="created by")),
                ("request", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="platform_campaign", to="campaigns.campaign", verbose_name="campaign request")),
            ],
            options={
                "verbose_name": "campaign",
                "verbose_name_plural": "campaigns",
                "ordering": ["-created_at", "-pk"],
                "constraints": [models.UniqueConstraint(fields=("channel", "external_id"), name="unique_platform_campaign_routing_id")],
            },
        ),
        migrations.RunPython(copy_to_records, copy_back),
    ]
