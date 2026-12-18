"""``MetaClient``: reading leads and ad account health (FR-7.6, FR-6.12; ROADMAP Q24).

Meta is never called: ``ad_channels.test_utils.meta_patches`` replaces it.
"""

import json

from django.test import TestCase, override_settings

from ad_channels.meta_ads.client import MetaError
from ad_channels.test_utils import NEW_TOKEN, REJECTED, TEST_KEYS, TOKEN, make_connected_bm, meta_patches
from adops import services as adops_services
from adops.models import BusinessManager, Health
from adops.test_utils import make_ad_account
from campaigns.integrations import client_for
from campaigns.integrations.base import IntegrationError
from campaigns.integrations.fake import sample_lead, sample_webhook
from leads.models import Lead
from leads.tests import WEBHOOKS, LeadSetup, signed

META_CLIENT = {"meta": "campaigns.integrations.meta.MetaClient"}


@TEST_KEYS
@override_settings(AD_PLATFORM_CLIENTS=META_CLIENT)
class AccountHealthTests(TestCase):
    def setUp(self):
        self.meta = meta_patches(self)
        self.bm = make_connected_bm()
        self.account = make_ad_account(business_manager=self.bm)
        self.client_ = client_for("meta")

    def test_active_is_healthy(self):
        self.meta.statuses[self.account.external_id] = 1
        self.assertEqual(self.client_.account_health(self.account), "healthy")
        self.assertEqual(self.meta.tokens, [TOKEN])

    def test_any_other_status_is_disabled(self):
        for status in (2, 3, 9, 101):
            with self.subTest(status=status):
                self.meta.statuses[self.account.external_id] = status
                self.assertEqual(self.client_.account_health(self.account), "disabled")

    def test_a_manager_without_a_valid_token_cannot_tell(self):
        """Review Focus 1: a broken token must never halt every account."""
        typed = BusinessManager.objects.create(name="Typed in", external_id="5")
        self.assertIsNone(self.client_.account_health(make_ad_account(business_manager=typed)))
        self.bm.token_status = BusinessManager.TokenStatus.INVALID
        self.bm.save()
        self.assertIsNone(self.client_.account_health(self.account))
        self.assertEqual(self.meta.tokens, [])

    def test_a_rejected_token_cannot_tell_and_is_marked_invalid(self):
        self.meta.status_error = REJECTED
        self.assertIsNone(self.client_.account_health(self.account))
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.INVALID)

    def test_no_access_to_the_account_keeps_the_token(self):
        self.meta.status_error = MetaError("No permission (Meta error 200)", token_rejected=True)
        with self.assertRaises(IntegrationError):
            self.client_.account_health(self.account)
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.VALID)

    def test_a_meta_failure_is_an_integration_error_without_the_token(self):
        self.meta.status_error = MetaError("Couldn't reach Meta; try again later.")
        with self.assertRaises(IntegrationError) as caught:
            self.client_.account_health(self.account)
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_the_scheduled_check_disables_what_meta_reports(self):
        self.meta.statuses[self.account.external_id] = 2
        self.assertEqual(adops_services.check_health(), 1)
        self.account.refresh_from_db()
        self.assertEqual(self.account.health, Health.DISABLED)


@TEST_KEYS
@override_settings(AD_PLATFORM_CLIENTS=META_CLIENT)
class FetchLeadTests(TestCase):
    def setUp(self):
        self.meta = meta_patches(self)
        self.meta.leads["900183_441"] = sample_lead("900183_441", "6001_7721")
        self.client_ = client_for("meta")

    def test_returns_the_json_as_meta_sends_it(self):
        make_connected_bm()
        data = self.client_.fetch_lead("900183_441")
        self.assertEqual(data, sample_lead("900183_441", "6001_7721"))
        self.assertEqual(data["adset_id"], "6001_7721")

    def test_tries_each_connected_manager_oldest_first(self):
        make_connected_bm(name="Old", business_id="1", token=NEW_TOKEN)
        make_connected_bm(name="New", business_id="2", token=TOKEN)
        self.meta.lead_errors[NEW_TOKEN] = MetaError("No access to this page's leads (Meta error 200)")
        self.assertEqual(self.client_.fetch_lead("900183_441")["id"], "900183_441")
        self.assertEqual(self.meta.tokens, [NEW_TOKEN, TOKEN])

    def test_skips_managers_without_a_valid_token(self):
        make_connected_bm(name="Broken", business_id="1", token=NEW_TOKEN, status="invalid")
        BusinessManager.objects.create(name="Typed in", external_id="3")
        make_connected_bm(name="Good", business_id="2")
        self.client_.fetch_lead("900183_441")
        self.assertEqual(self.meta.tokens, [TOKEN])

    def test_all_failing_is_an_integration_error_without_the_token(self):
        """Review Focus 2: the lead stays stored and is tried again."""
        make_connected_bm()
        self.meta.lead_errors[TOKEN] = MetaError("No access to this page's leads (Meta error 200)")
        with self.assertRaises(IntegrationError) as caught:
            self.client_.fetch_lead("900183_441")
        self.assertIn("1 tried", str(caught.exception))
        self.assertIn("Meta error 200", str(caught.exception))
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_no_access_to_the_lead_points_to_leads_access(self):
        """Lead Access Manager blocks the app: Meta answers 100/33 or a permission error (10, 200)."""
        make_connected_bm()
        for code, subcode in ((100, 33), (200, None), (10, None)):
            with self.subTest(code=code):
                self.meta.lead_errors[TOKEN] = MetaError("Unsupported get request.", code=code, subcode=subcode)
                with self.assertRaises(IntegrationError) as caught:
                    self.client_.fetch_lead("900183_441")
                self.assertIn("Unsupported get request.", str(caught.exception))
                self.assertIn("Leads access", str(caught.exception))

    def test_other_failures_have_no_leads_access_hint(self):
        make_connected_bm()
        self.meta.lead_errors[TOKEN] = MetaError("Couldn't reach Meta; try again later.")
        with self.assertRaises(IntegrationError) as caught:
            self.client_.fetch_lead("900183_441")
        self.assertNotIn("Leads access", str(caught.exception))

    def test_a_manager_without_access_to_the_page_keeps_its_token(self):
        """Meta's permission errors (10, 200) mean "not this page", not a broken token."""
        no_access = MetaError("Requires pages_manage_ads (Meta error 200)", token_rejected=True)
        bm = make_connected_bm(name="Other pages", business_id="1", token=NEW_TOKEN)
        make_connected_bm(name="Right page", business_id="2")
        self.meta.lead_errors[NEW_TOKEN] = no_access
        self.client_.fetch_lead("900183_441")
        bm.refresh_from_db()
        self.assertEqual(bm.token_status, BusinessManager.TokenStatus.VALID)

    def test_a_rejected_token_is_marked_invalid(self):
        bm = make_connected_bm()
        self.meta.lead_errors[TOKEN] = REJECTED
        with self.assertRaises(IntegrationError):
            self.client_.fetch_lead("900183_441")
        bm.refresh_from_db()
        self.assertEqual(bm.token_status, BusinessManager.TokenStatus.INVALID)

    def test_nothing_connected_says_what_to_do(self):
        with self.assertRaisesMessage(IntegrationError, "No Business Manager is connected"):
            self.client_.fetch_lead("900183_441")


@TEST_KEYS
@override_settings(**WEBHOOKS, AD_PLATFORM_CLIENTS=META_CLIENT)
class MetaLeadIntakeTests(LeadSetup):
    """End to end: a signed webhook, the lead read through MetaClient, delivered to an office (FR-7.6)."""

    def test_a_webhook_lead_reaches_an_office_of_the_ad_set(self):
        meta = meta_patches(self)
        make_connected_bm()
        meta.leads["900183_441"] = sample_lead("900183_441", self.ADSET)
        body = json.dumps(sample_webhook("900183_441")).encode()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                "/api/v1/webhooks/meta/leadgen", body, content_type="application/json",
                HTTP_X_HUB_SIGNATURE_256=signed(body),
            )
        self.assertEqual(response.json(), {"received": 1})
        lead = Lead.objects.get()
        self.assertIn(lead.office, {self.cairo, self.nour})
