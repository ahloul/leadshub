"""Demo ad accounts (manage.py seed_demo). Never run against production data.

Fourteen Meta accounts across three Business Managers, FR-6.11's minimum,
and two Google Ads accounts. Idempotent.
"""

from .models import AdAccount, BusinessManager

MANAGERS = ["LeadsHub BM 1", "LeadsHub BM 2", "LeadsHub BM 3"]
META_ACCOUNTS = 14
GOOGLE_ACCOUNTS = ["123-456-7890", "123-456-7891"]


def seed_ad_accounts():
    """Create the demo accounts if missing; returns the Meta and Google accounts."""
    managers = [
        BusinessManager.objects.get_or_create(name=name, defaults={"external_id": f"10{index:011d}"})[0]
        for index, name in enumerate(MANAGERS, start=1)
    ]
    meta = [
        AdAccount.objects.get_or_create(
            channel="meta",
            external_id=f"act_10293847{number:02d}",
            defaults={"business_manager": managers[(number - 1) % len(managers)], "name": f"Demo {number:02d}"},
        )[0]
        for number in range(1, META_ACCOUNTS + 1)
    ]
    google = [
        AdAccount.objects.get_or_create(channel="google", external_id=external_id, defaults={"name": "Demo"})[0]
        for external_id in GOOGLE_ACCOUNTS
    ]
    return meta, google
