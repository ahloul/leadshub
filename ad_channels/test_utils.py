"""Test helpers for the Meta integration: Meta is never called.

``meta_patches(test)`` replaces ``meta_ads.sync.client_for`` and
``exchange_code`` with one ``FakeMeta`` for the test's duration.
"""

import itertools
from unittest import mock

from cryptography.fernet import Fernet
from django.test import override_settings

from .meta_ads.client import OWNED, AdAccountInfo, LaunchState, LeadFormInfo, MetaError, PageInfo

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
        self.pages = {}  # business ID -> [PageInfo]
        self.pages_error = None
        self.subscribed = set()  # page IDs subscribed to leadgen (§4.3)
        self.subscribe_errors = {}  # page ID -> MetaError raised by subscribe_page
        self.subscribed_errors = {}  # page ID -> MetaError raised by page_subscribed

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

    def list_pages(self, business_id):
        if self.pages_error:
            raise self.pages_error
        return list(self.pages.get(business_id, []))

    def subscribe_page(self, page_id):
        if page_id in self.subscribe_errors:
            raise self.subscribe_errors[page_id]
        self.subscribed.add(page_id)

    def page_subscribed(self, page_id):
        if page_id in self.subscribed_errors:
            raise self.subscribed_errors[page_id]
        return page_id in self.subscribed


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


class FakeMetaLauncher:
    """An in-memory Meta for build tests (US-META-02): patch ``meta_ads.sync.client_for`` with it."""

    def __init__(self):
        self.calls = []  # (method, kwargs)
        self.fail_on = {}  # method name -> MetaError, raised once
        self.fail_always = {}  # method name -> MetaError, raised every time
        self.currency = "USD"
        self.pages = {"111": [PageInfo(id="p1", name="LeadsHub Homes", instagram_actor_id="ig1", owned=True)]}
        self.forms = {"p1": [LeadFormInfo(id="f1", name="Buyers form")]}
        self.subscribed = {"p1"}  # pages that send leadgen webhooks to the app (§4.3)
        self.interests = {"real estate": "600", "compounds": "700"}
        self.existing = {}  # (edge, name) -> id, for find_by_name, under any parent
        self.video_ready_answer = True
        self.state = LaunchState(campaign_status="ACTIVE", adset_status="ACTIVE", budget_cents=3000, end=None)
        self.tokens = []
        self._ids = itertools.count(1)

    def __call__(self, token):
        self.tokens.append(token)
        return self

    def _record(self, method, **kwargs):
        self.calls.append((method, kwargs))
        if method in self.fail_always:
            raise self.fail_always[method]
        if method in self.fail_on:
            raise self.fail_on.pop(method)

    def called(self, method):
        return [kwargs for name, kwargs in self.calls if name == method]

    def _id(self, prefix):
        """Digits, as Meta's IDs are; the prefix only keeps kinds apart."""
        kinds = {"c": 1202, "s": 1203, "img": 1204, "v": 1205, "cr": 1206, "ad": 1207}
        return f"{kinds[prefix]}{next(self._ids):011d}"

    def list_pages(self, business_id):
        self._record("list_pages", business_id=business_id)
        return list(self.pages.get(business_id, []))

    def list_lead_forms(self, page_id):
        self._record("list_lead_forms", page_id=page_id)
        return list(self.forms.get(page_id, []))

    def page_subscribed(self, page_id):
        self._record("page_subscribed", page_id=page_id)
        return page_id in self.subscribed

    def ad_account_currency(self, account_id):
        self._record("ad_account_currency", account_id=account_id)
        return self.currency

    def find_by_name(self, parent_id, edge, name):
        self._record("find_by_name", parent_id=parent_id, edge=edge, name=name)
        return self.existing.get((edge, name))

    def create_campaign(self, account_id, name):
        self._record("create_campaign", account_id=account_id, name=name)
        return self._id("c")

    def create_adset(self, account_id, **kwargs):
        self._record("create_adset", account_id=account_id, **kwargs)
        return self._id("s")

    def search_interest(self, name):
        self._record("search_interest", name=name)
        return self.interests.get(name.casefold())

    def upload_image(self, account_id, filename, data):
        self._record("upload_image", account_id=account_id, filename=filename)
        return self._id("img")

    def upload_video(self, account_id, filename, data):
        self._record("upload_video", account_id=account_id, filename=filename)
        return self._id("v")

    def video_ready(self, video_id):
        self._record("video_ready", video_id=video_id)
        return self.video_ready_answer

    def video_thumbnail(self, video_id):
        self._record("video_thumbnail", video_id=video_id)
        return "https://thumb.test/v.jpg"

    def create_ad_creative(self, account_id, **kwargs):
        self._record("create_ad_creative", account_id=account_id, **kwargs)
        return self._id("cr")

    def create_ad(self, account_id, **kwargs):
        self._record("create_ad", account_id=account_id, **kwargs)
        return self._id("ad")

    def set_status(self, object_id, status):
        self._record("set_status", object_id=object_id, status=status)

    def update_adset(self, adset_id, **kwargs):
        self._record("update_adset", adset_id=adset_id, **kwargs)

    def delete_object(self, object_id):
        self._record("delete_object", object_id=object_id)

    def read_launch(self, campaign_id, adset_id):
        self._record("read_launch", campaign_id=campaign_id, adset_id=adset_id)
        return self.state
