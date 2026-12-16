"""Staff pause, resume and end a campaign or a whole pool on Meta (owner, 2026-12-16).

``campaigns.services.switch_delivery`` and its buttons on "Campaigns on the
networks" in the admin. Meta is never called: ``FakeMetaLauncher`` stands in.
"""

from unittest import mock

from django.contrib.admin import helpers
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import override_settings
from django.utils import timezone

from ad_channels.meta_ads.client import MetaError
from ad_channels.models import MetaLaunch
from ad_channels.test_utils import TEST_KEYS, FakeMetaLauncher, make_connected_bm
from adops.test_utils import make_ad_account
from reviews import services as review_services
from reviews.models import ReviewTask
from reviews.tests import ReviewSetup

from . import selectors, services
from .models import (
    AccountStatus, Campaign, CampaignPool, ConnectedAccount, Destination, Platform, PlatformCampaign, PoolStatus,
    Status,
)

META_CLIENT = {"meta": "campaigns.integrations.meta.MetaClient"}
CHANGE_URL = "/en/admin/campaigns/platformcampaign/{}/change/"
DETAIL_URL = "/en/admin/campaigns/platformcampaign/{}/{}/"
LIST_URL = "/en/admin/campaigns/platformcampaign/"


@override_settings(AD_PLATFORM_CLIENTS=META_CLIENT, META_EGP_PER_USD=None)
class SwitchSetup(ReviewSetup):
    """A request for the broker's own Facebook page, built on Meta and recorded, so it is Live.

    Build on Meta makes a single campaign only for the broker's own page: a
    dark-page build opens a pool, and landing-page requests don't build yet.
    """

    def setUp(self):
        super().setUp()
        self.enterContext(TEST_KEYS)
        self.meta = FakeMetaLauncher()
        self.enterContext(mock.patch("ad_channels.meta_ads.sync.client_for", self.meta))
        self.meta_account = make_ad_account(external_id="act_1001", business_manager=make_connected_bm(),
                                            currency="USD")
        page = ConnectedAccount.objects.create(
            office=self.office, platform=Platform.FACEBOOK, handle="nour.realty",
            status=AccountStatus.VERIFIED, external_id="p1",
        )
        self.single = self.sent_campaign(destination=Destination.OWN_ACCOUNT, connected_account=page)
        self.record = self.build(self.single)
        self.meta.calls.clear()

    def build(self, campaign):
        task = ReviewTask.objects.get(campaign=campaign)
        review_services.approve(actor=self.buyer, task_id=task.pk)
        review_services.build_on_network(
            actor=self.buyer, task_id=task.pk, ad_account=self.meta_account, page_id="p1", lead_form_id="f1",
        )
        return PlatformCampaign.objects.get(request=campaign)

    def switch(self, change, actor=None, record=None):
        return services.switch_delivery(
            actor=actor or self.lead, platform_campaign_id=(record or self.record).pk, change=change
        )

    def status(self, campaign=None):
        campaign = campaign or self.single
        campaign.refresh_from_db()
        return campaign.status

    def launch(self):
        return MetaLaunch.objects.get(campaign=self.single)

    def meta_statuses(self):
        return [call["status"] for call in self.meta.called("set_status")]


class SwitchDeliveryTests(SwitchSetup):
    def test_the_lead_pauses_it_on_meta_and_the_request_follows(self):
        self.assertEqual(self.status(), Status.LIVE)
        self.switch("pause")
        self.assertEqual(self.meta.called("set_status"),
                         [{"object_id": self.launch().meta_campaign_id, "status": "PAUSED"}])
        self.assertEqual(self.launch().status, MetaLaunch.Status.PAUSED)
        self.assertEqual(self.status(), Status.PAUSED)

    def test_the_admin_resumes_what_was_paused(self):
        self.switch("pause")
        self.switch("resume", actor=self.admin)
        self.assertEqual(self.meta_statuses(), ["PAUSED", "ACTIVE"])
        self.assertEqual(self.launch().status, MetaLaunch.Status.ACTIVE)
        self.assertEqual(self.status(), Status.LIVE)

    def test_end_archives_it_on_meta(self):
        self.switch("end")
        self.assertEqual(self.meta_statuses(), ["ARCHIVED"])
        self.assertEqual(self.launch().status, MetaLaunch.Status.ARCHIVED)
        self.assertEqual(self.status(), Status.ENDED)

    def test_a_paused_campaign_can_be_ended(self):
        self.switch("pause")
        self.switch("end")
        self.assertEqual(self.meta_statuses(), ["PAUSED", "ARCHIVED"])
        self.assertEqual(self.status(), Status.ENDED)

    def test_roles_without_the_capability_are_refused_before_meta(self):
        for actor in (self.buyer, self.finance, self.content, self.owner):
            with self.subTest(actor=actor.username), self.assertRaises(PermissionDenied):
                self.switch("pause", actor=actor)
        self.assertEqual(self.meta.calls, [])
        self.assertEqual(self.status(), Status.LIVE)

    def test_moves_the_state_doesnt_allow_are_refused_before_meta(self):
        with self.assertRaisesMessage(ValidationError, "Live can't do that"):
            self.switch("resume")
        self.switch("pause")
        with self.assertRaisesMessage(ValidationError, "Paused can't do that"):
            self.switch("pause")
        self.switch("end")
        for change in ("pause", "resume", "end"):
            with self.subTest(change=change), self.assertRaisesMessage(ValidationError, "Ended can't do that"):
                self.switch(change)
        self.assertEqual(self.meta_statuses(), ["PAUSED", "ARCHIVED"])

    def test_an_unknown_change_is_refused(self):
        with self.assertRaises(ValidationError):
            self.switch("delete")
        self.assertEqual(self.meta.calls, [])

    def test_when_meta_refuses_the_request_keeps_its_status(self):
        self.meta.fail_on["set_status"] = MetaError("Meta is down")
        with self.assertRaisesMessage(ValidationError, "Meta is down"):
            self.switch("pause")
        self.assertEqual(self.status(), Status.LIVE)
        self.assertEqual(self.launch().status, MetaLaunch.Status.ACTIVE)
        self.assertIn("Meta is down", self.launch().last_error)

    def test_a_campaign_created_by_hand_is_refused(self):
        """No Meta build: LeadsHub can't reach it, so it never claims it paused it."""
        campaign = self.sent_campaign(destination=Destination.LANDING_PAGE)
        task = ReviewTask.objects.get(campaign=campaign)
        review_services.approve(actor=self.buyer, task_id=task.pk)
        review_services.create_campaign(actor=self.buyer, task_id=task.pk, external_id="120210000000077",
                                        ad_account=str(self.account.pk))
        record = PlatformCampaign.objects.get(request=campaign)
        with self.assertRaisesMessage(ValidationError, "didn't build this campaign"):
            self.switch("pause", record=record)
        self.assertEqual(self.meta.calls, [])
        self.assertEqual(self.status(campaign), Status.LIVE)

    def test_a_pool_member_is_refused(self):
        record = self.build(self.campaign)  # ReviewSetup's dark-page request opens a pool
        self.assertIsNotNone(record.pool_id)
        self.meta.calls.clear()
        with self.assertRaisesMessage(ValidationError, "pool"):
            self.switch("pause", record=record)
        self.assertEqual(self.meta.calls, [])

    def test_a_halted_campaign_is_refused(self):
        PlatformCampaign.objects.filter(pk=self.record.pk).update(halted_at=timezone.now())
        with self.assertRaisesMessage(ValidationError, "Relaunch"):
            self.switch("pause")
        self.assertEqual(self.meta.calls, [])

    def test_a_paused_campaign_still_routes_late_leads_and_counts_on_its_account(self):
        self.switch("pause")
        pool, records = selectors.routing_candidates("meta", self.record.external_id)
        self.assertEqual((pool, [r.pk for r in records]), (None, [self.record.pk]))
        self.assertIn(self.record, selectors.running_on_account(self.meta_account.pk)[0])


class SwitchAdminTests(SwitchSetup):
    def test_the_lead_and_the_admin_see_the_buttons(self):
        for user in (self.lead, self.admin):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                page = self.client.get(CHANGE_URL.format(self.record.pk)).content.decode()
                self.assertIn("Pause on the network", page)
                self.assertIn("End on the network", page)
                self.assertNotIn("Resume on the network", page)  # it is Live

    def test_a_buyer_and_finance_see_the_page_without_buttons(self):
        for user in (self.buyer, self.finance):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(CHANGE_URL.format(self.record.pk))
                self.assertEqual(response.status_code, 200)
                page = response.content.decode()
                for label in ("Pause on the network", "Resume on the network", "End on the network"):
                    self.assertNotIn(label, page)

    def test_a_detail_button_asks_first_then_pauses_on_post(self):
        self.client.force_login(self.lead)
        url = DETAIL_URL.format(self.record.pk, "pause_campaign")
        response = self.client.get(url)
        self.assertContains(response, "Pause these campaigns on the network?")
        self.assertEqual(self.meta.calls, [])  # a link alone changes nothing
        response = self.client.post(url, {"post": "yes"})
        self.assertRedirects(response, CHANGE_URL.format(self.record.pk), fetch_redirect_response=False)
        self.assertEqual(self.status(), Status.PAUSED)
        page = self.client.get(CHANGE_URL.format(self.record.pk)).content.decode()
        self.assertIn("Resume on the network", page)

    def test_the_resume_and_end_buttons(self):
        self.client.force_login(self.admin)
        self.switch("pause")
        self.client.post(DETAIL_URL.format(self.record.pk, "resume_campaign"), {"post": "yes"})
        self.assertEqual(self.status(), Status.LIVE)
        self.client.post(DETAIL_URL.format(self.record.pk, "end_campaign"), {"post": "yes"})
        self.assertEqual(self.status(), Status.ENDED)
        self.assertEqual(self.meta_statuses(), ["PAUSED", "ACTIVE", "ARCHIVED"])

    def test_a_buyer_posting_to_a_button_is_refused(self):
        self.client.force_login(self.buyer)
        self.client.post(DETAIL_URL.format(self.record.pk, "pause_campaign"), {"post": "yes"})
        self.assertEqual(self.status(), Status.LIVE)
        self.assertEqual(self.meta.calls, [])

    def test_meta_refusing_shows_its_reason(self):
        self.client.force_login(self.lead)
        self.meta.fail_on["set_status"] = MetaError("Meta is down")
        response = self.client.post(DETAIL_URL.format(self.record.pk, "pause_campaign"), {"post": "yes"},
                                    follow=True)
        self.assertContains(response, "Meta is down")
        self.assertEqual(self.status(), Status.LIVE)

    def test_list_pause_and_end_with_confirmation(self):
        self.client.force_login(self.lead)
        selected = {helpers.ACTION_CHECKBOX_NAME: [self.record.pk]}
        self.client.post(LIST_URL, {"action": "pause_campaigns", **selected})
        self.assertEqual(self.status(), Status.PAUSED)
        response = self.client.post(LIST_URL, {"action": "end_campaigns", **selected})
        self.assertContains(response, "End these campaigns on the network?")
        self.assertEqual(self.status(), Status.PAUSED)
        self.client.post(LIST_URL, {"action": "end_campaigns", "post": "yes", **selected})
        self.assertEqual(self.status(), Status.ENDED)

    def test_the_page_shows_the_request_status(self):
        self.client.force_login(self.lead)
        self.switch("pause")
        self.assertContains(self.client.get(CHANGE_URL.format(self.record.pk)), "Paused")


POOL_LIST_URL = "/en/admin/campaigns/campaignpool/"
POOL_DETAIL_URL = "/en/admin/campaigns/campaignpool/{}/{}/"
POOL_CHANGE_URL = "/en/admin/campaigns/campaignpool/{}/change/"


class PoolSwitchSetup(SwitchSetup):
    """ReviewSetup's dark-page request built on Meta opens a pool; the rival office's request joins it."""

    def setUp(self):
        super().setUp()
        self.opener = self.build(self.campaign)
        self.pool = self.opener.pool
        rival = self.sent_campaign(office=self.rival_office)
        task = ReviewTask.objects.get(campaign=rival)
        review_services.approve(actor=self.buyer, task_id=task.pk)
        review_services.create_campaign(actor=self.buyer, task_id=task.pk, pool=str(self.pool.pk))
        self.joiner = PlatformCampaign.objects.get(request=rival)
        self.meta.calls.clear()

    def switch_pool(self, change, actor=None, pool=None):
        return services.switch_pool(actor=actor or self.lead, pool_id=(pool or self.pool).pk, change=change)

    def statuses(self):
        self.pool.refresh_from_db()
        return self.pool.status, self.status(self.opener.request), self.status(self.joiner.request)


class PoolSwitchTests(PoolSwitchSetup):
    """Owner, 2026-12-16: pausing, resuming or ending a pool does it to every campaign in it."""

    def test_the_pool_has_two_members_on_one_ad_set(self):
        self.assertEqual(self.joiner.pool_id, self.pool.pk)
        self.assertEqual(self.joiner.external_id, self.opener.external_id)

    def test_pause_pauses_meta_the_pool_and_every_member(self):
        pool, moved = self.switch_pool("pause")
        self.assertEqual(self.meta_statuses(), ["PAUSED"])
        self.assertEqual(self.statuses(), (PoolStatus.PAUSED, Status.PAUSED, Status.PAUSED))
        self.assertEqual(len(moved), 2)

    def test_resume_brings_every_member_back(self):
        self.switch_pool("pause")
        self.switch_pool("resume", actor=self.admin)
        self.assertEqual(self.meta_statuses(), ["PAUSED", "ACTIVE"])
        self.assertEqual(self.statuses(), (PoolStatus.ACTIVE, Status.LIVE, Status.LIVE))

    def test_end_archives_and_ends_every_member(self):
        self.switch_pool("pause")
        self.switch_pool("end")
        self.assertEqual(self.meta_statuses(), ["PAUSED", "ARCHIVED"])
        self.assertEqual(self.statuses(), (PoolStatus.TERMINATED, Status.ENDED, Status.ENDED))

    def test_a_member_in_another_status_keeps_it(self):
        Campaign.objects.filter(pk=self.joiner.request_id).update(status=Status.PAUSED_LOW_BALANCE)
        pool, moved = self.switch_pool("pause")
        self.assertEqual([c.pk for c in moved], [self.opener.request_id])
        self.assertEqual(self.statuses(), (PoolStatus.PAUSED, Status.PAUSED, Status.PAUSED_LOW_BALANCE))

    def test_roles_without_the_capability_are_refused_before_meta(self):
        for user in (self.buyer, self.finance, self.content):
            with self.subTest(user=user.username), self.assertRaises(PermissionDenied):
                self.switch_pool("pause", actor=user)
        self.assertEqual(self.meta.calls, [])

    def test_wrong_moves_are_refused_before_meta(self):
        with self.assertRaisesMessage(ValidationError, "can't do that"):
            self.switch_pool("resume")
        self.switch_pool("end")
        self.meta.calls.clear()
        for change in ("pause", "resume", "end"):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                self.switch_pool(change)
        self.assertEqual(self.meta.calls, [])

    def test_when_meta_refuses_nothing_moves(self):
        self.meta.fail_on["set_status"] = MetaError("(#100) Not now (Meta error 100)")
        with self.assertRaisesMessage(ValidationError, "Not now"):
            self.switch_pool("pause")
        self.assertEqual(self.statuses(), (PoolStatus.ACTIVE, Status.LIVE, Status.LIVE))

    def test_a_halted_pool_is_refused(self):
        CampaignPool.objects.filter(pk=self.pool.pk).update(halted_at=timezone.now())
        with self.assertRaisesMessage(ValidationError, "Relaunch"):
            self.switch_pool("pause")
        self.assertEqual(self.meta.calls, [])

    def test_a_pool_made_by_hand_is_refused(self):
        """Its ad set wasn't built here: LeadsHub never claims it paused it."""
        CampaignPool.objects.filter(pk=self.pool.pk).update(external_id="120210000000088")
        with self.assertRaisesMessage(ValidationError, "didn't build this pool's ad set"):
            self.switch_pool("pause")
        self.assertEqual(self.meta.calls, [])
        self.assertEqual(self.statuses(), (PoolStatus.ACTIVE, Status.LIVE, Status.LIVE))


class PoolSwitchAdminTests(PoolSwitchSetup):
    def test_the_lead_and_the_admin_see_the_buttons(self):
        for user in (self.lead, self.admin):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                html = self.client.get(POOL_CHANGE_URL.format(self.pool.pk)).content.decode()
                self.assertIn("Pause pool on the network", html)
                self.assertIn("End pool on the network", html)
                self.assertNotIn("Resume pool on the network", html)

    def test_a_buyer_sees_the_pool_without_buttons(self):
        self.client.force_login(self.buyer)
        response = self.client.get(POOL_CHANGE_URL.format(self.pool.pk))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Pause pool on the network")

    def test_a_detail_button_asks_listing_every_member_then_pauses(self):
        self.client.force_login(self.lead)
        url = POOL_DETAIL_URL.format(self.pool.pk, "pause_pool")
        response = self.client.get(url)
        self.assertContains(response, "Pause these pools on the network?")
        self.assertContains(response, str(self.opener.request))
        self.assertContains(response, str(self.joiner.request))
        self.assertEqual(self.meta.calls, [])
        response = self.client.post(url, {"post": "yes"})
        self.assertRedirects(response, POOL_CHANGE_URL.format(self.pool.pk), fetch_redirect_response=False)
        self.assertEqual(self.statuses(), (PoolStatus.PAUSED, Status.PAUSED, Status.PAUSED))

    def test_a_buyer_posting_to_a_button_is_refused(self):
        self.client.force_login(self.buyer)
        self.client.post(POOL_DETAIL_URL.format(self.pool.pk, "pause_pool"), {"post": "yes"})
        self.assertEqual(self.statuses(), (PoolStatus.ACTIVE, Status.LIVE, Status.LIVE))
        self.assertEqual(self.meta.calls, [])

    def test_list_actions_ask_first(self):
        self.client.force_login(self.lead)
        selected = {helpers.ACTION_CHECKBOX_NAME: [self.pool.pk]}
        response = self.client.post(POOL_LIST_URL, {"action": "pause_pools", **selected})
        self.assertContains(response, "Pause these pools on the network?")
        self.assertEqual(self.statuses()[0], PoolStatus.ACTIVE)
        self.client.post(POOL_LIST_URL, {"action": "pause_pools", "post": "yes", **selected})
        self.assertEqual(self.statuses(), (PoolStatus.PAUSED, Status.PAUSED, Status.PAUSED))
        self.client.post(POOL_LIST_URL, {"action": "end_pools", "post": "yes", **selected})
        self.assertEqual(self.statuses(), (PoolStatus.TERMINATED, Status.ENDED, Status.ENDED))
