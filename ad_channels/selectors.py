"""Reads of the Meta integration's records for other apps (US-META-02)."""

from django.db.models import Count

from .models import MetaLaunch

# A build that holds its ad account: under way, or on Meta and not stopped.
HOLDING = (MetaLaunch.Status.BUILDING, MetaLaunch.Status.ACTIVE, MetaLaunch.Status.PAUSED)


def live_launch_counts(account_ids):
    """``{ad_account_id: builds}`` for the Meta builds that still hold each account."""
    rows = (
        MetaLaunch.objects.filter(ad_account_id__in=account_ids, status__in=HOLDING)
        .values("ad_account_id")
        .annotate(count=Count("pk"))
    )
    return {row["ad_account_id"]: row["count"] for row in rows}
