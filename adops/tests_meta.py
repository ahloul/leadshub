"""Connecting a Business Manager with Facebook Login for Business (US-META-01, FR-6.10).

Meta is never called: ``ad_channels.test_utils.meta_patches`` replaces it.
"""

from urllib.parse import parse_qs, urlparse

from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings

from accounts.roles import Role
from accounts.test_utils import make_user
from ad_channels.meta_ads.client import MetaError
from ad_channels.meta_ads.sync import (
    ConnectError, PageStatus, SubscribeResult, SyncError, connect_business, load_ad_accounts, page_statuses,
    recheck_token, subscribe_pages,
)
from ad_channels.meta_ads.client import SHARED, PageInfo
from ad_channels.test_utils import NEW_TOKEN, REJECTED, TEST_KEYS, TOKEN, account, make_connected_bm, meta_patches

from .models import AdAccount, BusinessManager, Health
from .test_utils import make_ad_account

BM_URL = "/en/admin/adops/businessmanager/"


@TEST_KEYS
class ConnectBusinessTests(TestCase):
    """A login code becomes a Business Manager with an encrypted token."""

    def setUp(self):
        self.meta = meta_patches(self)

    def test_creates_bm_with_encrypted_valid_token(self):
        bm, created = connect_business("the-code", "https://x/cb/")
        self.assertTrue(created)
        self.assertEqual((bm.external_id, bm.name), ("111", "BM One"))
        self.assertEqual(bm.get_token(), TOKEN)
        self.assertNotIn(TOKEN, bm.token_ciphertext)
        self.assertEqual(bm.token_status, BusinessManager.TokenStatus.VALID)
        self.assertIsNotNone(bm.token_checked_at)
        self.assertEqual(self.meta.exchanged, [("the-code", "https://x/cb/")])

    def test_existing_business_updates_token_no_new_row(self):
        old = make_connected_bm(name="Kept name", token=NEW_TOKEN, status="invalid", token_error="old")
        bm, created = connect_business("c", "u")
        self.assertFalse(created)
        self.assertEqual(BusinessManager.objects.count(), 1)
        old.refresh_from_db()
        self.assertEqual(
            (old.name, old.get_token(), old.token_status, old.token_error), ("Kept name", TOKEN, "valid", "")
        )

    def test_a_manager_typed_in_by_hand_gets_the_token(self):
        typed = BusinessManager.objects.create(name="Typed in", external_id="111")
        bm, created = connect_business("c", "u")
        self.assertFalse(created)
        self.assertEqual(bm.pk, typed.pk)
        typed.refresh_from_db()
        self.assertTrue(typed.has_valid_token)

    def test_connecting_a_deleted_business_brings_it_back(self):
        from django.utils import timezone

        old = BusinessManager.objects.create(name="Old BM", external_id="111", deleted_at=timezone.now())
        # No token is left to protect, so the right to replace one isn't needed.
        bm, created = connect_business("c", "u", may_replace=lambda existing: False)
        self.assertFalse(created)
        self.assertEqual(bm.pk, old.pk)
        old.refresh_from_db()
        self.assertIsNone(old.deleted_at)
        self.assertIsNone(old.deleted_by)
        self.assertTrue(old.has_valid_token)

    def test_a_name_already_used_by_another_manager_is_made_unique(self):
        BusinessManager.objects.create(name="BM One", external_id="999")
        bm, created = connect_business("c", "u")
        self.assertTrue(created)
        self.assertEqual(bm.name, "BM One (111)")

    def test_a_long_meta_name_is_cut_to_fit(self):
        self.meta.business = ("111", "B" * 300)
        bm, _ = connect_business("c", "u")
        self.assertEqual(len(bm.name), 100)

    def test_reconnect_to_different_business_refused(self):
        other = make_connected_bm(name="Other", business_id="222", token=NEW_TOKEN)
        with self.assertRaisesMessage(ConnectError, "different business"):
            connect_business("c", "u", expected=other)
        other.refresh_from_db()
        self.assertEqual(other.get_token(), NEW_TOKEN)
        self.assertFalse(BusinessManager.objects.filter(external_id="111").exists())

    def test_reconnect_same_business_replaces_token(self):
        bm = make_connected_bm(token=NEW_TOKEN)
        connect_business("c", "u", expected=bm)
        bm.refresh_from_db()
        self.assertEqual(bm.get_token(), TOKEN)

    def test_meta_errors_save_nothing(self):
        for attr in ("exchange_error", "business_error", "check_error"):
            with self.subTest(attr):
                setattr(self.meta, attr, REJECTED)
                with self.assertRaisesMessage(ConnectError, "Meta refused the connection"):
                    connect_business("c", "u")
                setattr(self.meta, attr, None)
        self.assertEqual(BusinessManager.objects.count(), 0)


@TEST_KEYS
class LoadAdAccountsTests(TestCase):
    """Reading a connected business's ad accounts from Meta (US-META-01, FR-6.10)."""

    def setUp(self):
        self.meta = meta_patches(self)
        self.bm = make_connected_bm()

    def test_loads_the_accounts_meta_lists_with_the_stored_token(self):
        self.meta.accounts["111"] = [account("act_1"), account("act_2")]
        result = load_ad_accounts(self.bm)
        self.assertEqual(result.created, 2)
        self.assertEqual(self.meta.tokens, [TOKEN])

    def test_a_meta_failure_raises_and_keeps_the_token(self):
        self.meta.list_error = MetaError("Couldn't reach Meta; try again later.")
        with self.assertRaisesMessage(SyncError, "Couldn't reach Meta"):
            load_ad_accounts(self.bm)
        self.bm.refresh_from_db()
        self.assertTrue(self.bm.has_valid_token)

    def test_an_expired_token_is_marked_invalid(self):
        self.meta.list_error = REJECTED
        with self.assertRaises(SyncError):
            load_ad_accounts(self.bm)
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.INVALID)


@TEST_KEYS
class RecheckTokenTests(TestCase):
    """The Recheck token action flags a token Meta no longer accepts."""

    def setUp(self):
        self.meta = meta_patches(self)
        self.bm = make_connected_bm()

    def test_revoked_token_is_flagged(self):
        self.meta.check_error = REJECTED
        recheck_token(self.bm)
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.INVALID)
        self.assertIn("Meta error 190", self.bm.token_error)

    def test_meta_outage_keeps_the_current_status(self):
        self.meta.check_error = MetaError("Couldn't reach Meta; try again later.")
        recheck_token(self.bm)
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.VALID)
        self.assertEqual(self.bm.token_error, "Couldn't reach Meta; try again later.")

    def test_a_manager_without_a_token_is_left_alone(self):
        typed = BusinessManager.objects.create(name="Typed in", external_id="5")
        recheck_token(typed)
        typed.refresh_from_db()
        self.assertEqual(typed.token_status, BusinessManager.TokenStatus.NONE)
        self.assertEqual(self.meta.tokens, [])

    def test_recheck_action_from_the_list(self):
        self.client.force_login(make_user("admin", Role.PLATFORM_ADMIN))
        self.meta.check_error = REJECTED
        response = self.client.post(BM_URL, {"action": "recheck_tokens", "_selected_action": [self.bm.pk]}, follow=True)
        self.assertContains(response, "token is Invalid")


NO_METADATA = MetaError("(#200) Requires pages_manage_metadata (Meta error 200)")


def two_pages():
    return [PageInfo(id="p1", name="Page One", instagram_actor_id=""),
            PageInfo(id="p2", name="Page Two", instagram_actor_id="", owned=False)]


@TEST_KEYS
class SubscribePagesTests(TestCase):
    """Connect subscribes every Page of the business to leadgen webhooks (SRS §4.3, US-META-01)."""

    def setUp(self):
        self.meta = meta_patches(self)
        self.bm = make_connected_bm()

    def test_subscribes_every_page(self):
        self.meta.pages["111"] = two_pages()
        self.assertEqual(subscribe_pages(self.bm), SubscribeResult(subscribed=2, failed=[]))
        self.assertEqual(self.meta.subscribed, {"p1", "p2"})
        self.assertEqual(self.meta.tokens, [TOKEN])

    def test_one_failing_page_is_reported_and_the_rest_subscribe(self):
        self.meta.pages["111"] = two_pages()
        self.meta.subscribe_errors["p1"] = NO_METADATA
        result = subscribe_pages(self.bm)
        self.assertEqual(result.subscribed, 1)
        self.assertEqual(result.failed, [("Page One", str(NO_METADATA))])
        self.assertEqual(self.meta.subscribed, {"p2"})

    def test_page_statuses_reads_each_page_live(self):
        self.meta.pages["111"] = two_pages()
        self.meta.subscribed = {"p1"}
        self.meta.subscribed_errors["p2"] = NO_METADATA
        self.assertEqual(page_statuses(self.bm), [
            PageStatus("p1", "Page One", True, True),
            PageStatus("p2", "Page Two", False, None, str(NO_METADATA)),
        ])

    def test_page_statuses_with_an_expired_token_raises_and_marks_it(self):
        self.meta.pages_error = REJECTED
        with self.assertRaises(SyncError):
            page_statuses(self.bm)
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.INVALID)

    def test_list_pages_failure_raises_sync_error(self):
        self.meta.pages_error = MetaError("Couldn't reach Meta; try again later.")
        with self.assertRaisesMessage(SyncError, "Couldn't reach Meta"):
            subscribe_pages(self.bm)

    def test_an_expired_token_is_marked_invalid(self):
        self.meta.pages_error = REJECTED
        with self.assertRaises(SyncError):
            subscribe_pages(self.bm)
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.INVALID)


@TEST_KEYS
@override_settings(
    META_APP_ID="1", META_APP_SECRET="app-secret-xyz", META_LOGIN_CONFIG_ID="cfg-9", META_API_VERSION="v27.0",
    META_LOGIN_REDIRECT_URI=None,
)
class ConnectViewTests(TestCase):
    """The admin's Facebook Login for Business round trip, on the adops Business Managers."""

    CONNECT = BM_URL + "connect/"
    CALLBACK = BM_URL + "connect/callback/"

    def setUp(self):
        self.meta = meta_patches(self)
        self.client.force_login(make_user("platform", Role.PLATFORM_ADMIN))

    def start(self, url=None):
        response = self.client.get(url or self.CONNECT)
        self.assertEqual(response.status_code, 302)
        return parse_qs(urlparse(response["Location"]).query)

    def finish(self, **params):
        state = self.client.session["meta_connect"]["state"]
        return self.client.get(self.CALLBACK, {"state": state, "code": "the-code", **params})

    def test_connect_redirects_to_dialog_with_state(self):
        response = self.client.get(self.CONNECT)
        url = urlparse(response["Location"])
        q = parse_qs(url.query)
        self.assertEqual(url.netloc + url.path, "www.facebook.com/v27.0/dialog/oauth")
        self.assertEqual(q["client_id"], ["1"])
        self.assertEqual(q["config_id"], ["cfg-9"])
        self.assertEqual(q["response_type"], ["code"])
        self.assertEqual(q["state"], [self.client.session["meta_connect"]["state"]])
        self.assertTrue(q["redirect_uri"][0].endswith("/en/admin/adops/businessmanager/connect/callback/"))
        self.assertNotIn("app-secret-xyz", response["Location"])

    def test_redirect_uri_is_language_independent(self):
        en = self.start()["redirect_uri"]
        ar = self.start(self.CONNECT.replace("/en/", "/ar/"))["redirect_uri"]
        self.assertEqual(en, ar)

    def test_callback_creates_and_opens_change_page(self):
        q = self.start()
        response = self.finish()
        bm = BusinessManager.objects.get(external_id="111")
        self.assertRedirects(response, f"{BM_URL}{bm.pk}/change/", fetch_redirect_response=False)
        self.assertEqual(self.meta.exchanged, [("the-code", q["redirect_uri"][0])])
        page = self.client.get(response["Location"])
        self.assertContains(page, "Connected BM One")
        self.assertContains(page, "••••1234")

    def test_list_offers_connect_and_the_page_offers_reconnect(self):
        bm = make_connected_bm()
        self.assertContains(self.client.get(BM_URL), "Connect with Facebook")
        self.assertContains(self.client.get(f"{BM_URL}{bm.pk}/change/"), "Reconnect with Facebook")

    def test_deleting_a_manager_from_the_list_and_its_page(self):
        bm = make_connected_bm()
        make_ad_account(business_manager=bm)
        page = f"{BM_URL}{bm.pk}/change/"
        self.assertContains(self.client.get(page), "delete_business_manager/")
        self.assertContains(self.client.get(f"{BM_URL}{bm.pk}/delete_business_manager/"),
                            "Delete these Business Managers?")
        data = {"action": "delete_business_managers", "_selected_action": [str(bm.pk)]}
        self.assertContains(self.client.post(BM_URL, data), "Their ad accounts are deleted with them")
        done = self.client.post(BM_URL, {**data, "post": "yes"}, follow=True)
        self.assertContains(done, "1 Business Manager deleted.")
        self.assertNotContains(self.client.get(BM_URL), "BM One")
        self.assertContains(self.client.get(BM_URL + "?deleted=yes"), "BM One")
        deleted = self.client.get(page)
        self.assertNotContains(deleted, "Reconnect with Facebook")
        self.assertNotContains(deleted, "delete_business_manager/")

    def test_connect_with_facebook_brings_back_a_deleted_manager_and_its_accounts(self):
        from adops import services

        bm = make_connected_bm()
        gone = make_ad_account(external_id="act_1", business_manager=bm)
        services.delete_business_managers(make_user("lead", Role.MEDIA_BUYER, Role.MEDIA_BUYING_LEAD), [bm.pk])
        self.meta.accounts = {"111": [account("act_1")]}
        self.start()
        page = self.client.get(self.finish()["Location"])
        self.assertContains(page, "1 brought back")
        bm.refresh_from_db()
        gone.refresh_from_db()
        self.assertFalse(bm.is_deleted)
        self.assertTrue(bm.has_valid_token)
        self.assertFalse(gone.is_deleted)

    def test_a_manager_counts_only_its_live_accounts(self):
        bm = make_connected_bm()
        make_ad_account(business_manager=bm)
        gone = make_ad_account(business_manager=bm)
        gone.deleted_at = gone.created_at
        gone.save(update_fields=["deleted_at"])
        self.assertEqual(self.client.get(BM_URL).context["cl"].result_list.get(pk=bm.pk).account_count, 1)

    def test_callback_returns_to_the_language_it_started_in(self):
        self.start(self.CONNECT.replace("/en/", "/ar/"))
        self.assertTrue(self.finish()["Location"].startswith("/ar/admin/"))

    def test_wrong_or_missing_state_refused_without_calling_meta(self):
        """Refused with a message on the list, not a bare 403, so the admin knows to start again."""
        for params, started in (({"code": "c", "state": "x"}, False), ({"code": "c", "state": "wrong"}, True),
                                ({"code": "c"}, True)):
            with self.subTest(params=params):
                if started:
                    self.start()
                response = self.client.get(self.CALLBACK, params, follow=True)
                self.assertEqual(response.redirect_chain[0], (BM_URL, 302))
                self.assertContains(response, "start again")
        self.assertEqual(self.meta.exchanged, [])
        self.assertFalse(BusinessManager.objects.exists())

    @override_settings(META_LOGIN_REDIRECT_URI="https://app.example.com/en/admin/adops/businessmanager/connect/callback/",
                       ALLOWED_HOSTS=["testserver", "app.example.com"])
    def test_connect_from_another_address_explains_instead_of_leaving(self):
        """Facebook returns to META_LOGIN_REDIRECT_URI: the sign-in cookie must be for that address."""
        response = self.client.get(self.CONNECT, follow=True)
        self.assertEqual(response.redirect_chain, [(BM_URL, 302)])
        self.assertContains(response, "https://app.example.com/en/admin/adops/businessmanager/")
        self.assertNotIn("meta_connect", self.client.session)
        there = self.client.get(self.CONNECT, HTTP_HOST="app.example.com", secure=True)
        self.assertTrue(there["Location"].startswith("https://www.facebook.com/"))
        self.assertEqual(BusinessManager.objects.count(), 0)

    def test_state_is_single_use(self):
        self.start()
        state = self.client.session["meta_connect"]["state"]
        self.client.get(self.CALLBACK, {"state": state, "code": "the-code"})
        again = self.client.get(self.CALLBACK, {"state": state, "code": "the-code"}, follow=True)
        self.assertContains(again, "already used")
        self.assertEqual(len(self.meta.exchanged), 1)

    def test_cancelled_login_saves_nothing(self):
        self.start()
        response = self.finish(code="", error="access_denied")
        self.assertRedirects(response, BM_URL, fetch_redirect_response=False)
        self.assertContains(self.client.get(BM_URL), "cancelled")
        self.assertEqual(BusinessManager.objects.count(), 0)

    def test_connect_error_shown_and_nothing_saved(self):
        self.meta.check_error = REJECTED
        self.start()
        response = self.finish()
        self.assertRedirects(response, BM_URL, fetch_redirect_response=False)
        self.assertContains(self.client.get(BM_URL), "Meta refused the connection")
        self.assertEqual(BusinessManager.objects.count(), 0)

    def test_reconnect_same_business_replaces_token(self):
        bm = make_connected_bm(token=NEW_TOKEN, status="invalid")
        self.start(f"{self.CONNECT}?bm={bm.pk}")
        response = self.finish()
        self.assertRedirects(response, f"{BM_URL}{bm.pk}/change/", fetch_redirect_response=False)
        bm.refresh_from_db()
        self.assertEqual((bm.get_token(), bm.token_status), (TOKEN, "valid"))

    def test_connect_loads_the_business_ad_accounts(self):
        self.meta.accounts["111"] = [
            account("act_1", name="Cairo ads", currency="EGP"), account("act_2", name="Giza ads"),
        ]
        self.start()
        page = self.client.get(self.finish()["Location"])
        self.assertContains(page, "2 ad accounts added, 0 updated")
        bm = BusinessManager.objects.get(external_id="111")
        cairo = AdAccount.objects.get(external_id="act_1")
        self.assertEqual(
            (cairo.business_manager, cairo.name, cairo.currency, cairo.health), (bm, "Cairo ads", "EGP", Health.HEALTHY)
        )
        self.assertEqual(bm.ad_accounts.count(), 2)

    def test_connect_subscribes_the_pages(self):
        self.meta.pages["111"] = two_pages()
        self.start()
        page = self.client.get(self.finish()["Location"])
        self.assertContains(page, "2 Pages now send their leads to LeadsHub.")
        self.assertEqual(self.meta.subscribed, {"p1", "p2"})

    def test_connect_names_each_page_that_failed(self):
        self.meta.accounts["111"] = [account("act_1")]
        self.meta.pages["111"] = two_pages()
        self.meta.subscribe_errors["p1"] = NO_METADATA
        self.start()
        page = self.client.get(self.finish()["Location"])
        self.assertContains(page, "1 Page now sends its leads to LeadsHub.")
        self.assertContains(page, "Page One doesn&#x27;t send its leads to LeadsHub")
        self.assertContains(page, "(#200) Requires pages_manage_metadata (Meta error 200)")
        bm = BusinessManager.objects.get(external_id="111")
        self.assertTrue(bm.has_valid_token)
        self.assertEqual(bm.ad_accounts.count(), 1)

    def page_lead(self, page_id, status, error="", minutes_ago=0):
        import datetime

        from django.utils import timezone

        from leads.models import InboundLead

        return InboundLead.objects.create(
            source="meta", external_id=f"{page_id}-{status}-{minutes_ago}", payload={"page_id": page_id},
            status=status, error=error, received_at=timezone.now() - datetime.timedelta(minutes=minutes_ago),
        )

    def next_steps(self, bm):
        return self.client.get(f"{BM_URL}{bm.pk}/change/")

    def test_next_steps_lists_every_page_live_with_what_to_do(self):
        """§4.3: one click here to Meta's Leads access, one there to allow the app (decided 2026-12-18)."""
        from campaigns.integrations.meta import LEADS_ACCESS_HINT

        bm = make_connected_bm()
        self.meta.pages["111"] = two_pages()
        self.meta.subscribed = {"p1"}
        self.page_lead("p1", "failed", error=f"Unsupported get request. (Meta error 100, subcode 33) {LEADS_ACCESS_HINT}")
        page = self.next_steps(bm)
        self.assertContains(page, "Next steps: 2 Pages don't send their leads to LeadsHub yet")
        self.assertContains(page, "Page One")
        self.assertContains(page, "Meta refused the last lead")
        self.assertContains(page, "Not subscribed")  # p2
        self.assertContains(page, f"{self.CONNECT}?bm={bm.pk}")
        self.assertContains(page, 'href="https://business.facebook.com/settings/?business_id=111"')
        self.assertContains(page, "Ask the Page&#x27;s owner")  # p2 is shared by a broker
        self.assertContains(page, 'href="https://developers.facebook.com/tools/lead-ads-testing"')
        self.assertContains(page, "assign app 1")

    def test_next_steps_done_when_subscribed_and_leads_arrive(self):
        bm = make_connected_bm()
        self.meta.pages["111"] = two_pages()[:1]
        self.meta.subscribed = {"p1"}
        self.page_lead("p1", "failed", error="old", minutes_ago=10)
        self.page_lead("p1", "unmapped")  # the latest one was read
        page = self.next_steps(bm)
        self.assertContains(page, "Every Page sends its leads to LeadsHub")
        self.assertContains(page, "Leads arrive")
        self.assertNotContains(page, "Allow the app under Leads access")

    def test_next_steps_without_a_lead_yet_asks_for_a_test_lead(self):
        bm = make_connected_bm()
        self.meta.pages["111"] = two_pages()[:1]
        self.meta.subscribed = {"p1"}
        page = self.next_steps(bm)
        self.assertContains(page, "No lead yet")
        self.assertContains(page, "Send a test lead")
        self.assertNotContains(page, f"{self.CONNECT}?bm={bm.pk}\"")

    def test_next_steps_shows_meta_errors_in_full(self):
        bm = make_connected_bm()
        self.meta.pages_error = MetaError("Couldn't reach Meta; try again later.")
        page = self.next_steps(bm)
        self.assertContains(page, "Meta couldn&#x27;t list this business&#x27;s Pages")
        self.assertContains(page, "Couldn&#x27;t reach Meta; try again later.")
        self.meta.pages_error = None
        self.meta.pages["111"] = two_pages()[:1]
        self.meta.subscribed_errors["p1"] = NO_METADATA
        self.assertContains(self.next_steps(bm), "(#200) Requires pages_manage_metadata (Meta error 200)")

    def test_no_meta_call_for_someone_who_may_not_see_the_manager(self):
        """Security review 2026-12-18: the permission check comes before any Meta call."""
        bm = make_connected_bm()
        self.meta.pages["111"] = two_pages()
        self.client.force_login(make_user("content", Role.CONTENT_MANAGER))
        response = self.next_steps(bm)
        self.assertIn(response.status_code, (302, 403))
        self.assertEqual(self.meta.tokens, [])

    def test_no_next_steps_without_a_valid_token(self):
        bm = make_connected_bm(status="invalid")
        self.meta.pages["111"] = two_pages()
        page = self.next_steps(bm)
        self.assertNotContains(page, "Next steps")
        self.assertEqual(self.meta.tokens, [])

    def test_connect_lands_on_the_next_steps(self):
        self.meta.pages["111"] = two_pages()
        self.start()
        page = self.client.get(self.finish()["Location"])
        self.assertContains(page, "Next steps:")
        self.assertNotContains(page, "Also allow LeadsHub")

    def test_connect_with_no_pages_says_zero(self):
        self.start()
        page = self.client.get(self.finish()["Location"])
        self.assertContains(page, "0 Pages now send their leads to LeadsHub.")
        self.assertNotContains(page, "doesn&#x27;t send its leads")

    def test_connect_warns_when_pages_cannot_be_listed(self):
        self.meta.accounts["111"] = [account("act_1")]
        self.meta.pages_error = MetaError("Couldn't reach Meta; try again later.")
        self.start()
        page = self.client.get(self.finish()["Location"])
        self.assertContains(page, "its Pages couldn&#x27;t be subscribed to leads: Couldn&#x27;t reach Meta")
        self.assertEqual(BusinessManager.objects.get(external_id="111").ad_accounts.count(), 1)

    def test_an_inactive_meta_account_is_loaded_disabled(self):
        from reviews.models import ReviewTask

        self.meta.accounts["111"] = [account("act_1", status=2)]
        self.start()
        self.finish()
        self.assertEqual(AdAccount.objects.get().health, Health.DISABLED)
        self.assertFalse(ReviewTask.objects.exists())

    def test_reconnect_updates_without_duplicates(self):
        bm = make_connected_bm(token=NEW_TOKEN)
        make_ad_account(external_id="act_1", business_manager=bm, name="Old", health=Health.DISABLED)
        self.meta.accounts["111"] = [account("act_1", name="New"), account("act_2")]
        self.start(f"{self.CONNECT}?bm={bm.pk}")
        page = self.client.get(self.finish()["Location"])
        self.assertContains(page, "1 ad accounts added, 1 updated")
        self.assertEqual(AdAccount.objects.count(), 2)
        one = AdAccount.objects.get(external_id="act_1")
        self.assertEqual((one.name, one.health), ("New", Health.DISABLED))

    def test_an_account_owned_elsewhere_stays_there(self):
        owner = BusinessManager.objects.create(name="Owner BM", external_id="777")
        make_ad_account(external_id="act_1", business_manager=owner)
        self.meta.accounts["111"] = [account("act_1", ownership=SHARED)]
        self.start()
        page = self.client.get(self.finish()["Location"])
        self.assertContains(page, "0 ad accounts added, 0 updated")
        self.assertEqual(AdAccount.objects.get().business_manager, owner)

    def test_an_owned_account_moves_here(self):
        old = BusinessManager.objects.create(name="Old BM", external_id="777")
        make_ad_account(external_id="act_1", business_manager=old)
        self.meta.accounts["111"] = [account("act_1")]
        self.start()
        self.finish()
        self.assertEqual(AdAccount.objects.get().business_manager.external_id, "111")

    def test_loading_failure_keeps_the_token_and_warns(self):
        self.meta.list_error = MetaError("Couldn't reach Meta; try again later.")
        self.start()
        response = self.finish()
        bm = BusinessManager.objects.get(external_id="111")
        self.assertRedirects(response, f"{BM_URL}{bm.pk}/change/", fetch_redirect_response=False)
        page = self.client.get(response["Location"])
        self.assertContains(page, "its ad accounts couldn&#x27;t be loaded: Couldn&#x27;t reach Meta")
        self.assertContains(page, "Reconnect to try again")
        self.assertTrue(bm.has_valid_token)
        self.assertFalse(AdAccount.objects.exists())

    def test_an_expired_token_while_loading_is_marked_invalid(self):
        self.meta.list_error = REJECTED
        self.start()
        page = self.client.get(self.finish()["Location"])
        self.assertContains(page, "couldn&#x27;t be loaded")
        bm = BusinessManager.objects.get(external_id="111")
        self.assertEqual(bm.token_status, BusinessManager.TokenStatus.INVALID)

    def test_reconnect_to_other_business_refused(self):
        bm = make_connected_bm(name="Other", business_id="222", token=NEW_TOKEN)
        self.start(f"{self.CONNECT}?bm={bm.pk}")
        self.finish()
        bm.refresh_from_db()
        self.assertEqual(bm.get_token(), NEW_TOKEN)
        self.assertEqual(BusinessManager.objects.count(), 1)

    def test_add_only_user_cannot_replace_an_existing_token(self):
        bm = make_connected_bm(token=NEW_TOKEN)
        user = make_user("adder", Role.MEDIA_BUYER)  # Views Business Managers, can't change them.
        user.user_permissions.add(Permission.objects.get(codename="add_businessmanager"))
        self.client.force_login(user)
        self.start()
        response = self.finish()
        self.assertRedirects(response, BM_URL, fetch_redirect_response=False)
        self.assertContains(self.client.get(BM_URL), "already connected")
        bm.refresh_from_db()
        self.assertEqual(bm.get_token(), NEW_TOKEN)

    def test_view_only_role_refused(self):
        bm = make_connected_bm()
        self.client.force_login(make_user("buyer", Role.MEDIA_BUYER))
        self.assertEqual(self.client.get(self.CONNECT).status_code, 403)
        self.assertEqual(self.client.get(f"{self.CONNECT}?bm={bm.pk}").status_code, 403)
        self.assertEqual(self.meta.exchanged, [])

    def test_reconnect_unknown_bm_is_404(self):
        self.assertEqual(self.client.get(f"{self.CONNECT}?bm=999").status_code, 404)
        self.assertEqual(self.client.get(f"{self.CONNECT}?bm=abc").status_code, 404)

    def test_anonymous_goes_to_login(self):
        self.client.logout()
        response = self.client.get(self.CONNECT)
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("facebook.com", response["Location"])

    @override_settings(META_LOGIN_CONFIG_ID=None)
    def test_not_configured_shows_error(self):
        response = self.client.get(self.CONNECT)
        self.assertRedirects(response, BM_URL, fetch_redirect_response=False)
        self.assertContains(self.client.get(BM_URL), "META_LOGIN_CONFIG_ID")

    def test_arabic_admin_gets_arabic_messages(self):
        self.start(self.CONNECT.replace("/en/", "/ar/"))
        response = self.finish()
        self.assertContains(self.client.get(response["Location"]), "تم ربط")

    def test_no_secret_in_any_response(self):
        self.meta.check_error = MetaError("bad")
        self.start()
        failed = self.finish()
        self.meta.check_error = None
        self.start()
        ok = self.finish()
        for response in (failed, ok):
            page = self.client.get(response["Location"]).content.decode()
            for secret in (TOKEN, "the-code", "app-secret-xyz"):
                self.assertNotIn(secret, page)
                self.assertNotIn(secret, response["Location"])


@TEST_KEYS
class AddMetaAdAccountTests(TestCase):
    """Staff add each Meta ad account; it is checked against its Business Manager (decided 2026-12-14)."""

    ADD = "/en/admin/adops/adaccount/add/"

    def setUp(self):
        from ad_channels.test_utils import account

        self.meta = meta_patches(self)
        self.bm = make_connected_bm()
        self.meta.accounts["111"] = [account("act_100200300", name="Cairo ads", currency="EGP")]
        self.client.force_login(make_user("platform", Role.PLATFORM_ADMIN))

    def add(self, external_id="act_100200300", *, channel="meta", bm=None, name=""):
        data = {
            "channel": channel,
            "external_id": external_id,
            "name": name,
            # The health history inline's management form.
            "health_changes-TOTAL_FORMS": "0",
            "health_changes-INITIAL_FORMS": "0",
        }
        if channel == "meta":
            data["business_manager"] = (bm or self.bm).pk
        return self.client.post(self.ADD, data)

    def test_meta_account_takes_name_and_currency_from_meta(self):
        response = self.add()
        self.assertEqual(response.status_code, 302, response.content.decode()[:500])
        account = AdAccount.objects.get(external_id="act_100200300")
        self.assertEqual((account.name, account.currency), ("Cairo ads", "EGP"))
        self.assertEqual(self.meta.tokens, [TOKEN])

    def test_a_name_typed_by_staff_is_kept(self):
        self.add(name="Our name")
        self.assertEqual(AdAccount.objects.get(external_id="act_100200300").name, "Our name")

    def test_meta_account_must_belong_to_the_business_manager(self):
        response = self.add("act_999999999")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "isn&#x27;t an ad account of BM One")
        self.assertFalse(AdAccount.objects.exists())

    def test_a_manager_typed_in_by_hand_is_not_checked(self):
        """Master's manual flow: without Facebook Login, staff add accounts as before."""
        typed = BusinessManager.objects.create(name="Typed in", external_id="555")
        response = self.add("act_7770001", bm=typed)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(AdAccount.objects.get(external_id="act_7770001").currency, "")
        self.assertEqual(self.meta.tokens, [])

    def test_a_manager_whose_token_stopped_working_must_reconnect(self):
        self.bm.token_status = BusinessManager.TokenStatus.INVALID
        self.bm.save()
        response = self.add()
        self.assertContains(response, "Reconnect BM One with Facebook first")
        self.assertFalse(AdAccount.objects.exists())
        self.assertEqual(self.meta.tokens, [])

    def test_a_meta_failure_is_shown_without_the_token(self):
        self.meta.list_error = MetaError("Couldn't reach Meta; try again later.")
        response = self.add()
        self.assertContains(response, "Couldn&#x27;t reach Meta")
        self.assertNotContains(response, TOKEN)
        self.assertFalse(AdAccount.objects.exists())

    def test_a_rejected_token_marks_the_manager_invalid(self):
        self.meta.list_error = REJECTED
        self.add()
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.INVALID)

    def test_google_account_is_not_checked(self):
        response = self.add("123-456-7890", channel="google")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.meta.tokens, [])
