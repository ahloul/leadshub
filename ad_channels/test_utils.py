"""Test helpers for the Meta integration: Meta is never called.

``meta_patches(test)`` replaces ``meta_ads.sync.client_for`` and
``exchange_code`` with one ``FakeMeta`` for the test's duration.
"""

from unittest import mock

from cryptography.fernet import Fernet
from django.test import override_settings

from .meta_ads.client import OWNED, AdAccountInfo, MetaError

TOKEN = "EAAB-secret-system-user-token-1234"
NEW_TOKEN = "EAAB-another-secret-token-9876"
REJECTED = MetaError("Error validating access token (Meta error 190)", token_rejected=True)
TEST_KEYS = override_settings(META_TOKEN_KEYS=[Fernet.generate_key().decode()])


def account(id_="act_1", *, name="Account 1", status=1, ownership=OWNED, currency="USD"):
    return AdAccountInfo(id=id_, name=name, status=status, ownership=ownership, currency=currency)


class FakeMeta:
    """Stands in for ``meta_ads.sync.client_for`` and the ``MetaClient`` it returns."""

    def __init__(self):
        self.accounts = {}  # business ID -> [AdAccountInfo]
        self.check_error = None
        self.list_error = None
        self.tokens = []
        self.business = ("111", "BM One")
        self.business_error = None
        self.exchanged = []
        self.exchange_error = None

    def __call__(self, token):
        self.tokens.append(token)
        return self

    def check_access(self, business_id):
        if self.check_error:
            raise self.check_error

    def business_for_token(self):
        if self.business_error:
            raise self.business_error
        return self.business

    def exchange_code(self, code, redirect_uri):
        """Stands in for ``meta_ads.sync.exchange_code``."""
        self.exchanged.append((code, redirect_uri))
        if self.exchange_error:
            raise self.exchange_error
        return TOKEN

    def list_ad_accounts(self, business_id):
        if self.list_error:
            raise self.list_error
        return list(self.accounts.get(business_id, []))


def meta_patches(test):
    """Patch Meta for ``test`` (a TestCase) and return the ``FakeMeta``."""
    meta = FakeMeta()
    for target, fake in (
        ("ad_channels.meta_ads.sync.client_for", meta),
        ("ad_channels.meta_ads.sync.exchange_code", meta.exchange_code),
    ):
        patcher = mock.patch(target, fake)
        patcher.start()
        test.addCleanup(patcher.stop)
    return meta


def make_connected_bm(name="BM One", business_id="111", *, token=TOKEN, status="valid", **fields):
    """An ``adops.BusinessManager`` connected with Facebook Login."""
    from adops.models import BusinessManager

    bm = BusinessManager(name=name, external_id=business_id, token_status=status, **fields)
    bm.set_token(token)
    bm.save()
    return bm
