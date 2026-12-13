"""Test helpers for the platform's ad accounts (ROADMAP M9)."""

import itertools

from .models import AdAccount, BusinessManager

_numbers = itertools.count(1)


def make_ad_account(channel="meta", external_id=None, *, business_manager=None, **fields):
    """A healthy ad account; Meta ones get a Business Manager (made if not given)."""
    number = next(_numbers)
    if external_id is None:
        external_id = f"act_{1000000000 + number}" if channel == "meta" else f"123-456-{number:04d}"
    if channel == "meta" and business_manager is None:
        business_manager, _ = BusinessManager.objects.get_or_create(name="Test BM")
    return AdAccount.objects.create(
        channel=channel, external_id=external_id, business_manager=business_manager, **fields
    )
