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
REJECTED = MetaError("Error validating access token (Meta error 190)", token_rejected=True, token_invalid=True)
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
        self.leads = {}  # leadgen id -> JSON of GET /{leadgen_id}
        self.lead_errors = {}  # token -> MetaError raised by get_lead
        self.statuses = {}  # act_... -> Meta account_status
        self.status_error = None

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

    def get_lead(self, lead_id):
        token = self.tokens[-1]
        if token in self.lead_errors:
            raise self.lead_errors[token]
        if lead_id not in self.leads:
            raise MetaError(f"Lead {lead_id} not found (Meta error 100)")
        return dict(self.leads[lead_id])

    def account_status(self, account_id):
        if self.status_error:
            raise self.status_error
        return self.statuses.get(account_id, 1)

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
