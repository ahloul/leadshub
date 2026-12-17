"""Ad account spreading and relaunch (SRS §4.2, FR-6.10 to FR-6.12; ROADMAP M9, Q24)."""

import datetime
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone, translation

from campaigns.integrations.fake import FakeClient, sample_lead, sample_webhook
from campaigns.models import CampaignPool, Destination, PlatformCampaign, Relaunch, Status
from leads import services as lead_services
from leads.models import InboundLead, InboundStatus, Lead
from reviews import services as review_services
from reviews.models import SLA, Kind, ReviewTask, TaskStatus
from reviews.tests import ReviewSetup, live

from . import selectors, services
from .models import AdAccount, BusinessManager, Health, HealthChange, Immutable
from .test_utils import make_ad_account

FAKE_META = {"meta": "campaigns.integrations.fake.FakeClient"}


class AdAccountModelTests(TestCase):
    def setUp(self):
        self.enterContext(translation.override("en"))

    def test_codes_and_formats(self):
        account = make_ad_account(external_id="act_1234567890")
        self.assertEqual(account.code, f"ACC-{account.pk:02d}")
        account.full_clean()

        for channel, external_id in (("meta", "1234567890"), ("google", "act_1234567890"), ("google", "1234567890")):
            with self.subTest(channel=channel, external_id=external_id):
                bad = AdAccount(channel=channel, external_id=external_id, business_manager=account.business_manager)
                with self.assertRaises(ValidationError) as caught:
                    bad.full_clean()
                self.assertIn("external_id", caught.exception.error_dict)
        AdAccount(channel="google", external_id="123-456-7890").full_clean()  # no Business Manager needed

    def test_a_meta_account_needs_a_business_manager(self):
        with self.assertRaises(ValidationError) as caught:
            AdAccount(channel="meta", external_id="act_1234567890").full_clean()
        self.assertIn("business_manager", caught.exception.error_dict)

    def test_one_account_per_channel_and_id(self):
        make_ad_account(external_id="act_1234567890")
        with self.assertRaises(ValidationError):
            AdAccount(channel="meta", external_id="act_1234567890",
                      business_manager=BusinessManager.objects.get()).full_clean()

    def test_deleted_accounts_are_kept_and_set_apart(self):
        kept, gone = make_ad_account(), make_ad_account()
        gone.deleted_at = timezone.now()
        gone.save(update_fields=["deleted_at"])
        self.assertEqual(list(AdAccount.objects.alive()), [kept])
        self.assertEqual(list(AdAccount.objects.deleted()), [gone])
        self.assertEqual(AdAccount.objects.count(), 2)
        self.assertTrue(gone.is_deleted)
        self.assertFalse(kept.is_deleted)

    def test_health_history_is_never_changed(self):
        account = make_ad_account()
        change = HealthChange.objects.create(account=account, from_health=Health.HEALTHY, to_health=Health.DISABLED)
        with self.assertRaises(Immutable):
            change.save()
        with self.assertRaises(Immutable):
            change.delete()


class AdAccountSetup(ReviewSetup):
    """The review setup, with campaigns Live on the platform's ad accounts."""

    def setUp(self):
        super().setUp()
        FakeClient.leads = {}
        FakeClient.health = {}

    def go_live(self, office=None, *, account=None, external_id="120210000000001", pool=None, **fields):
        """A request approved and created on the network by the lead, as on the task page."""
        campaign = self.sent_campaign(office, **fields)
        task = ReviewTask.objects.get(campaign=campaign)
        review_services.approve(actor=self.lead, task_id=task.pk)
        ids = {"pool": str(pool.pk)} if pool else {
            "external_id": external_id, "ad_account": str((account or self.account).pk),
        }
        review_services.create_campaign(actor=self.lead, task_id=task.pk, **ids)
        return PlatformCampaign.objects.select_related("request", "pool").get(request=campaign)

    def single(self, office=None, **fields):
        """Not poolable: a landing-page request runs on its own ad set."""
        return self.go_live(office, destination=Destination.LANDING_PAGE, **fields)

    def deliver(self, leadgen_id, adset):
        """A Meta lead stored as the webhook stores it, then routed (leads.services)."""
        FakeClient.leads[leadgen_id] = sample_lead(leadgen_id, adset)
        [inbound_id] = lead_services.record_meta_webhook(sample_webhook(leadgen_id))
        with override_settings(AD_PLATFORM_CLIENTS=FAKE_META):
            lead_services.process(inbound_id)
        return InboundLead.objects.get(pk=inbound_id)


class SpreadingTests(AdAccountSetup):
    """FR-6.10, FR-6.11: campaigns go to the least loaded healthy account."""

    def test_the_least_loaded_healthy_account_is_suggested(self):
        other_bm = BusinessManager.objects.create(name="Second BM")
        busy = self.account
        quiet = make_ad_account(business_manager=other_bm)
        disabled = make_ad_account(health=Health.DISABLED)
        google = make_ad_account("google")
        self.single(account=busy)

        choices = selectors.account_choices("meta")
        self.assertEqual([choice["pk"] for choice in choices], [quiet.pk, busy.pk])
        self.assertEqual([choice["suggested"] for choice in choices], [True, False])
        self.assertEqual([choice["load"] for choice in choices], [0, 1])
        self.assertNotIn(disabled.pk, [choice["pk"] for choice in choices])
        self.assertEqual([choice["pk"] for choice in selectors.account_choices("google")], [google.pk])

    def test_a_tie_goes_to_the_less_busy_business_manager(self):
        bm = self.account.business_manager
        same_bm = make_ad_account(business_manager=bm)
        other_bm = make_ad_account(business_manager=BusinessManager.objects.create(name="Second BM"))
        self.single(account=self.account)
        # same_bm and other_bm carry nothing, but same_bm's manager carries one ad set.
        self.assertEqual(selectors.suggested_account("meta")["pk"], other_bm.pk)
        self.assertNotEqual(selectors.suggested_account("meta")["pk"], same_bm.pk)

    def test_a_pool_counts_once_however_many_members(self):
        pooled = self.go_live(external_id="6001772100000")
        self.go_live(self.rival_office, pool=pooled.pool)
        self.assertEqual(selectors.account_choices("meta")[0]["load"], 1)

    def test_only_healthy_accounts_of_the_channel_are_accepted(self):
        disabled = make_ad_account(health=Health.DISABLED)
        google = make_ad_account("google")
        review_services.approve(actor=self.buyer, task_id=self.task.pk)
        for account_id in (disabled.pk, google.pk, 999999, "act_1234567890"):
            with self.subTest(account=account_id):
                with self.assertRaises(ValidationError) as caught:
                    review_services.create_campaign(
                        actor=self.buyer, task_id=self.task.pk, external_id="120210000000001", ad_account=account_id
                    )
                self.assertIn("ad_account", caught.exception.error_dict)
        self.refresh()
        self.assertTrue(self.task.awaiting_deployment)

    def test_the_spread_warning(self):
        spread = selectors.spread()
        self.assertTrue(spread.below_minimum)
        self.assertEqual((spread.healthy_accounts, spread.business_managers), (1, 1))
        managers = [BusinessManager.objects.create(name=f"BM {n}") for n in range(3)]
        for number in range(13):
            make_ad_account(business_manager=managers[number % 3])
        self.assertFalse(selectors.spread().below_minimum)  # 14 accounts across 4 managers
        AdAccount.objects.filter(business_manager__in=managers[1:]).update(health=Health.DISABLED)
        self.assertTrue(selectors.spread().below_minimum)

    def test_the_queue_warns_below_the_minimum(self):
        self.client.force_login(self.buyer)
        self.assertContains(self.client.get("/en/back-office/queue/"), "healthy Meta ad accounts")
        managers = [BusinessManager.objects.create(name=f"BM {n}") for n in range(3)]
        for number in range(14):
            make_ad_account(business_manager=managers[number % 3])
        self.assertNotContains(self.client.get("/en/back-office/queue/"), "healthy Meta ad accounts")

    def test_the_task_page_offers_healthy_accounts_with_the_suggestion_chosen(self):
        quiet = make_ad_account(business_manager=BusinessManager.objects.create(name="Second BM"))
        make_ad_account(external_id="act_5555555555", health=Health.DISABLED)
        self.single(account=self.account)
        review_services.approve(actor=self.buyer, task_id=self.task.pk)
        self.client.force_login(self.buyer)
        html = self.client.get(f"/en/back-office/queue/{self.task.pk}/").content.decode()
        self.assertIn(f'<option value="{quiet.pk}" selected>{quiet.code}', html)
        self.assertIn(self.account.code, html)
        self.assertNotIn("act_5555555555", html)


def soft_delete(obj):
    """Mark ``obj`` deleted as the delete service does, without its checks."""
    obj.deleted_at = timezone.now()
    obj.save(update_fields=["deleted_at"])


class DeletedAreHiddenTests(AdAccountSetup):
    """Task 1 (soft delete): a deleted account or manager is offered nowhere (FR-6.11)."""

    def test_a_deleted_account_is_offered_nowhere(self):
        gone = make_ad_account()
        soft_delete(gone)
        self.assertNotIn(gone, selectors.usable_accounts("meta"))
        self.assertIsNone(selectors.usable_account("meta", gone.pk))
        self.assertNotIn(gone.pk, [choice["pk"] for choice in selectors.account_choices("meta")])
        self.assertNotIn(gone, selectors.healthy_accounts_to_check())

    def test_a_deleted_account_does_not_count_toward_the_minimum(self):
        before = selectors.spread()
        soft_delete(self.account)
        after = selectors.spread()
        self.assertEqual(after.healthy_accounts, before.healthy_accounts - 1)
        self.assertEqual(after.business_managers, before.business_managers - 1)

    def test_a_deleted_manager_is_offered_nowhere(self):
        bm = BusinessManager(name="Gone BM", external_id="999")
        bm.set_token("t" * 20)
        bm.token_status = BusinessManager.TokenStatus.VALID
        bm.save()
        soft_delete(bm)
        self.assertNotIn(bm, selectors.connected_business_managers())
        self.client.force_login(self.lead)
        self.assertNotContains(self.client.get("/en/admin/adops/adaccount/add/"), "Gone BM")
        self.assertNotContains(self.client.get("/en/admin/adops/adaccount/"), "Gone BM")  # the list filter


class DeleteTests(AdAccountSetup):
    """Task 1 (soft delete, §4.2): delete only what nothing runs on; the row is kept."""

    def launch(self, account, status):
        from ad_channels.models import MetaLaunch

        campaign = self.sent_campaign()
        return MetaLaunch.objects.create(
            campaign=campaign, ad_account=account, page_id="p1", lead_form_id="f1",
            budget_kind=campaign.budget_kind, budget_usd=campaign.platform_budget_usd, status=status,
        )

    def assert_refused(self, account, part):
        with self.assertRaises(ValidationError) as caught:
            services.delete_ad_accounts(self.lead, [account.pk])
        [message] = caught.exception.messages
        self.assertIn(f"{account.code} can't be deleted while something runs on it: {part}", message)
        self.assertIn("Stop or move them first, then delete it.", message)
        account.refresh_from_db()
        self.assertIsNone(account.deleted_at)

    def test_deleting_an_idle_account_keeps_the_row(self):
        idle = make_ad_account()
        self.assertEqual(services.delete_ad_accounts(self.lead, [idle.pk]), 1)
        idle.refresh_from_db()
        self.assertIsNotNone(idle.deleted_at)
        self.assertEqual(idle.deleted_by, self.lead)

    def test_a_running_campaign_refuses_the_delete(self):
        self.single()
        self.assert_refused(self.account, "1 running campaign.")

    def test_a_pool_refuses_the_delete(self):
        self.go_live(external_id="6001772100000")
        self.assert_refused(self.account, "1 pool.")

    def test_a_meta_build_refuses_the_delete(self):
        from ad_channels.models import MetaLaunch

        for status in (MetaLaunch.Status.BUILDING, MetaLaunch.Status.ACTIVE, MetaLaunch.Status.PAUSED):
            with self.subTest(status=status):
                account = make_ad_account()
                self.launch(account, status)
                self.assert_refused(account, "1 Meta build.")

    def test_an_open_relaunch_task_refuses_the_delete(self):
        self.single()
        services.disable_account(self.lead, self.account.pk)  # halts it, opens its relaunch task
        self.assert_refused(self.account, "1 open relaunch task.")

    def test_several_things_are_all_named(self):
        self.single(external_id="120210000000001")
        self.single(external_id="120210000000002")
        self.go_live(external_id="6001772100000")
        self.assert_refused(self.account, "2 running campaigns and 1 pool.")

    def test_ended_and_stopped_things_do_not_block(self):
        from ad_channels.models import MetaLaunch

        ended = self.single()
        ended.request.end()
        pooled = self.go_live(external_id="6001772100000")
        CampaignPool.objects.filter(pk=pooled.pool_id).update(status="terminated")
        self.launch(self.account, MetaLaunch.Status.ARCHIVED)
        self.launch(self.account, MetaLaunch.Status.BUILD_FAILED)
        self.assertEqual(services.delete_ad_accounts(self.lead, [self.account.pk]), 1)

    def test_a_blocked_row_refuses_the_whole_batch(self):
        self.single()
        idle = make_ad_account()
        with self.assertRaises(ValidationError) as caught:
            services.delete_ad_accounts(self.lead, [idle.pk, self.account.pk])
        self.assertEqual(len(caught.exception.messages), 1)
        idle.refresh_from_db()
        self.assertIsNone(idle.deleted_at)

    def test_deleting_again_changes_nothing(self):
        idle = make_ad_account()
        services.delete_ad_accounts(self.lead, [idle.pk])
        first = AdAccount.objects.get(pk=idle.pk).deleted_at
        self.assertEqual(services.delete_ad_accounts(self.admin, [idle.pk]), 0)
        idle.refresh_from_db()
        self.assertEqual((idle.deleted_at, idle.deleted_by), (first, self.lead))

    def test_only_staff_who_manage_master_data_delete(self):
        idle = make_ad_account()
        bm = BusinessManager.objects.create(name="Idle BM")
        for user in (self.buyer, self.owner, self.content, self.finance):
            with self.subTest(user=user.username):
                with self.assertRaises(PermissionDenied):
                    services.delete_ad_accounts(user, [idle.pk])
                with self.assertRaises(PermissionDenied):
                    services.delete_business_managers(user, [bm.pk])
        idle.refresh_from_db()
        self.assertIsNone(idle.deleted_at)

    def test_deleting_a_manager_deletes_its_accounts_and_forgets_the_token(self):
        bm = BusinessManager(name="Old BM", external_id="4242")
        bm.set_token("EAAB-secret-9999")
        bm.token_status = BusinessManager.TokenStatus.VALID
        bm.save()
        accounts = [make_ad_account(business_manager=bm) for _ in range(2)]
        self.assertEqual(services.delete_business_managers(self.lead, [bm.pk]), 1)
        bm.refresh_from_db()
        self.assertEqual((bm.token_ciphertext, bm.token_hint, bm.token_error), ("", "", ""))
        self.assertEqual(bm.token_status, BusinessManager.TokenStatus.NONE)
        self.assertEqual(bm.deleted_by, self.lead)
        for account in accounts:
            account.refresh_from_db()
            self.assertEqual(account.deleted_by, self.lead)

    def test_a_manager_with_anything_running_on_an_account_is_refused(self):
        self.single()
        bm = self.account.business_manager
        with self.assertRaises(ValidationError) as caught:
            services.delete_business_managers(self.lead, [bm.pk])
        self.assertIn(
            f"{bm} can't be deleted while something runs on its ad accounts: 1 running campaign.",
            caught.exception.messages[0],
        )
        bm.refresh_from_db()
        self.assertIsNone(bm.deleted_at)

    def test_recording_a_campaign_locks_its_account(self):
        """§4.2: creating a campaign waits for a delete in progress on its account, then sees it."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as queries:
            self.single()
        self.assertTrue(
            any('FROM "adops_adaccount"' in q["sql"] and "FOR UPDATE" in q["sql"] for q in queries.captured_queries)
        )

    def test_service_rechecks_at_the_moment_of_the_change(self):
        idle = make_ad_account()
        self.assertFalse(selectors.running_on([idle.pk]).any)  # what the confirmation page saw
        self.single(account=idle)  # then a campaign went live on it
        with self.assertRaises(ValidationError):
            services.delete_ad_accounts(self.lead, [idle.pk])


class DisableTests(AdAccountSetup):
    """FR-6.12: a disabled account halts its campaigns and opens their relaunch tasks."""

    def test_only_staff_who_manage_master_data_disable_an_account(self):
        for user in (self.buyer, self.owner, self.content, self.finance):
            with self.subTest(user=user.username):
                with self.assertRaises(PermissionDenied):
                    services.disable_account(user, self.account.pk)
        self.account.refresh_from_db()
        self.assertEqual(self.account.health, Health.HEALTHY)
        services.disable_account(self.lead, self.account.pk)
        with self.assertRaises(ValidationError):  # once
            services.disable_account(self.admin, self.account.pk)

    def test_disabling_halts_what_runs_on_it_and_opens_a_task_per_ad_set(self):
        single = self.single(external_id="120210000000001")
        pooled = self.go_live(external_id="6001772100000")
        member = self.go_live(self.rival_office, pool=pooled.pool)
        ended = self.single(external_id="120210000000003")
        ended.request.end()
        elsewhere = self.single(account=make_ad_account(), external_id="120210000000004")
        now = timezone.now()

        change = services.disable_account(self.lead, self.account.pk, "Meta notice: policy review", now=now)

        self.account.refresh_from_db()
        self.assertEqual((self.account.health, self.account.health_changed_at), (Health.DISABLED, now))
        self.assertEqual((change.changed_by, change.reason, change.campaigns_halted),
                         (self.lead, "Meta notice: policy review", 2))
        for record, halted in ((single, True), (pooled, True), (member, True), (ended, False), (elsewhere, False)):
            with self.subTest(record=record.request.code):
                record.refresh_from_db()
                self.assertEqual(record.is_halted, halted)
        pooled.pool.refresh_from_db()
        self.assertTrue(pooled.pool.is_halted)
        # ROADMAP Q24: the broker's request doesn't change.
        self.assertEqual(single.request.__class__.objects.get(pk=single.request_id).status, Status.LIVE)

        tasks = ReviewTask.objects.filter(kind=Kind.RELAUNCH).order_by("pk")
        self.assertEqual(
            [(task.campaign_id, task.pool_id, task.relaunch_from_id) for task in tasks],
            [(single.request_id, None, self.account.pk), (pooled.request_id, pooled.pool_id, self.account.pk)],
        )
        for task in tasks:
            self.assertEqual((task.status, task.due_at), (TaskStatus.OPEN, now + SLA))
            self.assertTrue(task.brief.content["relaunch"])

    def test_the_relaunch_brief_says_where_to_move_it(self):
        healthy = make_ad_account(external_id="act_7777777777")
        pooled = self.go_live(external_id="6001772100000")
        self.go_live(self.rival_office, pool=pooled.pool)
        services.disable_account(self.lead, self.account.pk)
        brief = ReviewTask.objects.get(kind=Kind.RELAUNCH).brief.content
        relaunch = brief["relaunch"]
        self.assertEqual(relaunch["reason"], "ad_account_disabled")
        self.assertEqual(relaunch["disabled_ad_account"], {"code": self.account.code, "id": "act_1234567890"})
        self.assertEqual(relaunch["suggested_ad_account"], {"code": healthy.code, "id": "act_7777777777"})
        self.assertEqual(relaunch["replaces_routing_key"], "6001772100000")
        self.assertEqual(relaunch["pool"]["id"], pooled.pool.code)
        self.assertEqual([m["client"] for m in relaunch["pool"]["members"]], ["Nour Realty", "Cairo Homes"])
        self.assertEqual(brief["campaign"]["budget"], {"mode": "daily", "amount_usd": 51.72})  # two × 25.86
        self.assertTrue(brief["notes_for_agent"].startswith("The ad account was disabled."))

    def test_leads_for_a_halted_ad_set_wait_and_a_halted_pool_takes_no_one(self):
        pooled = self.go_live(external_id="6001772100000")
        services.disable_account(self.lead, self.account.pk)
        inbound = self.deliver("lead-1", "6001772100000")
        self.assertEqual(inbound.status, InboundStatus.UNMAPPED)
        self.assertFalse(Lead.objects.exists())
        joining = self.sent_campaign(self.rival_office)
        from campaigns import selectors as campaign_selectors

        self.assertEqual(list(campaign_selectors.matching_pools(joining)), [])
        self.assertTrue(pooled.pool.__class__.objects.get(pk=pooled.pool_id).is_halted)

    def test_restoring_an_account(self):
        with self.assertRaises(ValidationError):  # not disabled
            services.restore_account(self.lead, self.account.pk)
        services.disable_account(self.lead, self.account.pk)
        with self.assertRaises(PermissionDenied):
            services.restore_account(self.buyer, self.account.pk)
        services.restore_account(self.lead, self.account.pk, "Reinstated after appeal")
        self.account.refresh_from_db()
        self.assertTrue(self.account.is_healthy)
        self.assertEqual(
            list(self.account.health_changes.values_list("to_health", flat=True)), [Health.HEALTHY, Health.DISABLED]
        )

    def test_the_network_check_disables_what_it_reports(self):
        single = self.single()
        services.check_health()  # the manual client can't tell
        self.account.refresh_from_db()
        self.assertTrue(self.account.is_healthy)

        FakeClient.health = {"act_1234567890": "disabled"}
        with override_settings(AD_PLATFORM_CLIENTS=FAKE_META):
            self.assertEqual(services.check_health(), 1)
            self.assertEqual(services.check_health(), 0)  # once
        self.account.refresh_from_db()
        self.assertEqual(self.account.health, Health.DISABLED)
        change = self.account.health_changes.get()
        self.assertIsNone(change.changed_by)
        single.refresh_from_db()
        self.assertTrue(single.is_halted)
        self.assertTrue(ReviewTask.objects.filter(kind=Kind.RELAUNCH, campaign=single.request).exists())

    def test_the_health_check_is_scheduled(self):
        from django_q.models import Schedule

        from leadshub.jobs import PREFIX, SCHEDULES, sync_schedules

        self.assertEqual(SCHEDULES["ad account health"]["func"], "adops.services.check_health")
        sync_schedules()
        self.assertTrue(Schedule.objects.filter(name=PREFIX + "ad account health").exists())


class RelaunchTests(AdAccountSetup):
    """FR-6.12: the buyer records the new ad set; waiting leads follow it."""

    def disabled_task(self, record):
        services.disable_account(self.lead, record.ad_account_id)
        return ReviewTask.objects.get(kind=Kind.RELAUNCH, campaign=record.request)

    def test_a_relaunch_task_has_nothing_to_approve(self):
        task = self.disabled_task(self.single())
        for decide in (review_services.approve, lambda **kw: review_services.reject(reasons="No", **kw)):
            with self.assertRaises(ValidationError):
                decide(actor=self.lead, task_id=task.pk)
        with self.assertRaises(ValidationError):  # and "Create campaign" isn't for it
            review_services.create_campaign(actor=self.lead, task_id=task.pk, external_id="120210000000009",
                                            ad_account=str(self.account.pk))

    def test_relaunching_a_campaign_moves_it_and_its_waiting_leads(self):
        single = self.single(external_id="120210000000001")
        task = self.disabled_task(single)
        waiting = self.deliver("lead-1", "120210000000001")
        self.assertEqual(waiting.status, InboundStatus.UNMAPPED)
        healthy = make_ad_account()

        with self.assertRaises(PermissionDenied):  # no review capability
            review_services.relaunch(actor=self.content, task_id=task.pk, external_id="120210000000009",
                                     ad_account=str(healthy.pk))
        cases = [
            ({"external_id": "abc", "ad_account": str(healthy.pk)}, "external_id"),
            ({"external_id": "120210000000009", "ad_account": str(self.account.pk)}, "ad_account"),  # disabled
            ({"external_id": "120210000000001", "ad_account": str(healthy.pk)}, "external_id"),  # its old ID
        ]
        for ids, field in cases:
            with self.subTest(ids=ids):
                with self.assertRaises(ValidationError) as caught:
                    review_services.relaunch(actor=self.buyer, task_id=task.pk, **ids)
                self.assertIn(field, caught.exception.error_dict)

        with self.captureOnCommitCallbacks(execute=True):
            review_services.relaunch(actor=self.buyer, task_id=task.pk, external_id="120210000000009",
                                     ad_account=str(healthy.pk), network_campaign_id="120200000000009")
        task.refresh_from_db()
        self.assertEqual((task.status, task.decided_by, task.deployed_by),
                         (TaskStatus.RELAUNCHED, self.buyer, self.buyer))
        single.refresh_from_db()
        self.assertEqual((single.external_id, single.ad_account, single.network_campaign_id, single.is_halted),
                         ("120210000000009", healthy, "120200000000009", False))
        relaunch = Relaunch.objects.get()
        self.assertEqual(
            (relaunch.platform_campaign, relaunch.old_external_id, relaunch.old_ad_account, relaunch.new_ad_account),
            (single, "120210000000001", self.account, healthy),
        )
        # The lead that waited went to the campaign, and one still sent to the old ad set follows it.
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, InboundStatus.DELIVERED)
        self.assertEqual(self.deliver("lead-2", "120210000000001").status, InboundStatus.DELIVERED)
        self.assertEqual(self.deliver("lead-3", "120210000000009").status, InboundStatus.DELIVERED)
        self.assertEqual(set(Lead.objects.values_list("request_id", flat=True)), {single.request_id})

        with self.assertRaises(ValidationError):  # once
            review_services.relaunch(actor=self.buyer, task_id=task.pk, external_id="120210000000010",
                                     ad_account=str(healthy.pk))
        with self.assertRaises(Exception):
            relaunch.save()

    def test_relaunching_a_pool_moves_every_member(self):
        pooled = self.go_live(external_id="6001772100000")
        member = self.go_live(self.rival_office, pool=pooled.pool)
        task = self.disabled_task(pooled)
        healthy = make_ad_account()
        review_services.relaunch(actor=self.lead, task_id=task.pk, external_id="6001772100009",
                                 ad_account=str(healthy.pk))
        pool = CampaignPool.objects.get()
        self.assertEqual((pool.external_id, pool.ad_account, pool.is_halted), ("6001772100009", healthy, False))
        for record in (pooled, member):
            record.refresh_from_db()
            self.assertEqual((record.external_id, record.ad_account, record.is_halted),
                             ("6001772100009", healthy, False))
        self.assertEqual(Relaunch.objects.get().pool, pool)
        self.assertEqual(self.deliver("lead-1", "6001772100000").status, InboundStatus.DELIVERED)

    def test_the_relaunch_page(self):
        from reviews.views import ReviewTaskView

        task = self.disabled_task(self.single())
        healthy = make_ad_account()
        url = f"/en/back-office/queue/{task.pk}/"
        self.client.force_login(self.buyer)
        html = self.client.get(url).content.decode()
        self.assertIn('dj-submit="relaunch"', html)
        self.assertNotIn('dj-click="approve"', html)
        self.assertIn(self.account.code, html)  # the disabled account, named
        self.assertIn(f'<option value="{healthy.pk}" selected>', html)
        self.assertNotIn(f'<option value="{self.account.pk}"', html)

        client = live(ReviewTaskView, self.buyer, url, pk=task.pk)
        client.send_event("relaunch", external_id="x", ad_account=str(healthy.pk))
        self.assertIn("external_id", client.get_state()["field_errors"])
        client.send_event("relaunch", external_id="120210000000009", ad_account=str(healthy.pk))
        task.refresh_from_db()
        self.assertEqual(task.status, TaskStatus.RELAUNCHED)

        content = live(ReviewTaskView, self.content, url, pk=task.pk)
        self.assertEqual(content.send_event("relaunch", external_id="1")["error"], "Permission denied")

    def test_the_queue_lists_relaunch_tasks(self):
        self.disabled_task(self.single())
        self.client.force_login(self.buyer)
        self.assertContains(self.client.get("/en/back-office/queue/"), "Relaunch on a healthy account")


class ConfidentialityTests(AdAccountSetup):
    """SRS §2.2, FR-9.14: brokers never see an account, its health or a relaunch."""

    def test_portal_pages_show_nothing_of_the_account(self):
        single = self.single()
        services.disable_account(self.lead, self.account.pk)
        self.client.force_login(self.owner)
        for url in ("/en/portal/campaigns/", f"/en/portal/campaigns/{single.request_id}/", "/en/portal/"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                for secret in (self.account.code, "act_1234567890", "Halted", "elaunch", "ad account"):
                    self.assertNotIn(secret, html)
        for url in ("/en/admin/adops/adaccount/", "/en/admin/campaigns/relaunch/"):
            self.assertNotEqual(self.client.get(url).status_code, 200)


class AdminTests(AdAccountSetup):
    URL = "/en/admin/adops/adaccount/"

    def test_who_sees_and_changes_ad_accounts(self):
        for user, status in ((self.buyer, 200), (self.lead, 200), (self.admin, 200), (self.content, 403),
                             (self.finance, 403)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.URL).status_code, status)
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(self.URL + "add/").status_code, 403)
        self.assertNotContains(self.client.get(self.URL), "disable_accounts")
        self.client.force_login(self.lead)
        self.assertEqual(self.client.get(self.URL + "add/").status_code, 200)
        self.assertContains(self.client.get(self.URL), "disable_accounts")
        self.assertContains(self.client.get(self.URL), "Keep at least 14")  # FR-6.11 warning

    def test_disabling_asks_for_confirmation_and_a_reason(self):
        single = self.single()
        self.client.force_login(self.lead)
        data = {"action": "disable_accounts", "_selected_action": [str(self.account.pk)]}
        confirm = self.client.post(self.URL, data)
        self.assertEqual(confirm.status_code, 200)
        self.assertContains(confirm, "Mark these ad accounts disabled?")
        self.assertContains(confirm, "1 running ad set to relaunch")
        self.assertContains(confirm, 'name="reason"')
        self.account.refresh_from_db()
        self.assertTrue(self.account.is_healthy)  # nothing yet

        response = self.client.post(self.URL, {**data, "post": "yes", "reason": "Policy review"}, follow=True)
        self.assertContains(response, "relaunch tasks are in the review queue")
        self.account.refresh_from_db()
        self.assertEqual(self.account.health, Health.DISABLED)
        self.assertEqual(self.account.health_changes.get().reason, "Policy review")
        single.refresh_from_db()
        self.assertTrue(single.is_halted)

        restore = {"action": "restore_accounts", "_selected_action": [str(self.account.pk)]}
        self.assertContains(self.client.post(self.URL, restore), "Mark these ad accounts healthy again?")
        self.client.post(self.URL, {**restore, "post": "yes", "reason": "Reinstated"})
        self.account.refresh_from_db()
        self.assertTrue(self.account.is_healthy)

    def test_a_buyer_cant_run_the_action(self):
        self.client.force_login(self.buyer)
        self.client.post(self.URL, {"action": "disable_accounts", "_selected_action": [str(self.account.pk)],
                                    "post": "yes"})
        self.account.refresh_from_db()
        self.assertTrue(self.account.is_healthy)

    def test_deleting_asks_for_confirmation_then_hides_the_row(self):
        idle = make_ad_account(name="Idle one")
        self.client.force_login(self.lead)
        data = {"action": "delete_ad_accounts", "_selected_action": [str(idle.pk)]}
        confirm = self.client.post(self.URL, data)
        self.assertContains(confirm, "Delete these ad accounts?")
        self.assertContains(confirm, "Nothing changes on Meta.")
        self.assertContains(confirm, "Yes, delete them")
        self.assertNotContains(confirm, 'name="reason"')
        idle.refresh_from_db()
        self.assertIsNone(idle.deleted_at)

        done = self.client.post(self.URL, {**data, "post": "yes"}, follow=True)
        self.assertContains(done, "1 ad account deleted.")
        idle.refresh_from_db()
        self.assertEqual(idle.deleted_by, self.lead)
        self.assertNotContains(self.client.get(self.URL), idle.external_id)
        self.assertContains(self.client.get(self.URL + "?deleted=yes"), idle.external_id)
        self.assertContains(self.client.get(self.URL + "?deleted=all"), idle.external_id)

    def test_a_running_account_shows_the_big_error_and_no_button(self):
        self.single()
        self.client.force_login(self.lead)
        data = {"action": "delete_ad_accounts", "_selected_action": [str(self.account.pk)]}
        page = self.client.post(self.URL, data)
        self.assertContains(page, "Nothing was deleted.")
        self.assertContains(page, "can&#x27;t be deleted while something runs on it: 1 running campaign.")
        self.assertNotContains(page, "Yes, delete them")
        forced = self.client.post(self.URL, {**data, "post": "yes"}, follow=True)
        self.assertContains(forced, "can&#x27;t be deleted while something runs on it")
        self.account.refresh_from_db()
        self.assertIsNone(self.account.deleted_at)

    def test_a_buyer_cant_delete(self):
        idle = make_ad_account()
        self.client.force_login(self.buyer)
        self.assertNotContains(self.client.get(self.URL), "delete_ad_accounts")
        self.client.post(self.URL, {"action": "delete_ad_accounts", "_selected_action": [str(idle.pk)], "post": "yes"})
        self.assertEqual(self.client.get(f"{self.URL}{idle.pk}/delete_ad_account/").status_code, 403)
        idle.refresh_from_db()
        self.assertIsNone(idle.deleted_at)

    def test_the_detail_page_offers_delete_and_a_deleted_page_is_read_only(self):
        idle = make_ad_account(name="Before")
        self.client.force_login(self.lead)
        page = f"{self.URL}{idle.pk}/change/"
        self.assertContains(self.client.get(page), "delete_ad_account/")
        confirm = self.client.get(f"{self.URL}{idle.pk}/delete_ad_account/")
        self.assertContains(confirm, "Delete these ad accounts?")
        self.assertContains(confirm, f'action="{self.URL}"')
        self.client.post(self.URL, {"action": "delete_ad_accounts", "_selected_action": [str(idle.pk)], "post": "yes"})

        deleted = self.client.get(page)
        self.assertEqual(deleted.status_code, 200)
        self.assertNotContains(deleted, "delete_ad_account/")
        self.assertNotContains(deleted, 'name="_save"')
        self.assertEqual(self.client.get(f"{self.URL}{idle.pk}/delete_ad_account/").status_code, 403)
        self.client.post(page, {"name": "After", "business_manager": str(idle.business_manager_id)})
        idle.refresh_from_db()
        self.assertEqual(idle.name, "Before")

    def test_the_disable_action_skips_deleted_accounts(self):
        idle = make_ad_account()
        services.delete_ad_accounts(self.lead, [idle.pk])
        self.client.force_login(self.lead)
        self.client.post(self.URL, {"action": "disable_accounts", "_selected_action": [str(idle.pk)], "post": "yes"})
        idle.refresh_from_db()
        self.assertTrue(idle.is_healthy)

    def test_the_ids_are_fixed_once_saved(self):
        self.client.force_login(self.lead)
        html = self.client.get(f"{self.URL}{self.account.pk}/change/").content.decode()
        self.assertNotIn('name="external_id"', html)
        self.assertNotIn('name="health"', html)
        self.assertIn('name="business_manager"', html)

    def test_adding_an_account_checks_its_format(self):
        self.client.force_login(self.lead)
        bm = self.account.business_manager
        response = self.client.post(self.URL + "add/", {
            "channel": "meta", "external_id": "12345", "name": "", "business_manager": str(bm.pk),
            "health_changes-TOTAL_FORMS": "0", "health_changes-INITIAL_FORMS": "0",
        })
        self.assertEqual(response.status_code, 200)  # the form again, with the error
        self.assertFalse(AdAccount.objects.filter(external_id="12345").exists())
        self.client.post(self.URL + "add/", {
            "channel": "meta", "external_id": "act_9999999999", "name": "", "business_manager": str(bm.pk),
            "health_changes-TOTAL_FORMS": "0", "health_changes-INITIAL_FORMS": "0",
        })
        self.assertTrue(AdAccount.objects.filter(external_id="act_9999999999").exists())

    def test_adding_a_deleted_account_by_hand_brings_it_back(self):
        gone = make_ad_account(external_id="act_5555555555", name="Old name")
        services.delete_ad_accounts(self.lead, [gone.pk])
        count = AdAccount.objects.count()
        self.client.force_login(self.lead)
        response = self.client.post(self.URL + "add/", {
            "channel": "meta", "external_id": "act_5555555555", "name": "New name",
            "business_manager": str(self.account.business_manager_id),
            "health_changes-TOTAL_FORMS": "0", "health_changes-INITIAL_FORMS": "0",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(AdAccount.objects.count(), count)
        gone.refresh_from_db()
        self.assertEqual((gone.deleted_at, gone.deleted_by, gone.name), (None, None, "New name"))

    def test_adding_a_deleted_manager_by_hand_brings_it_back(self):
        gone = BusinessManager.objects.create(name="Old", external_id="4040")
        services.delete_business_managers(self.lead, [gone.pk])
        self.client.force_login(self.lead)
        response = self.client.post("/en/admin/adops/businessmanager/add/", {"name": "Renamed", "external_id": "4040"})
        self.assertEqual(response.status_code, 302)
        gone.refresh_from_db()
        self.assertEqual((gone.deleted_at, gone.name), (None, "Renamed"))

    def test_a_manager_with_a_deleted_managers_name_but_another_id_is_new(self):
        gone = BusinessManager.objects.create(name="Old", external_id="1")
        services.delete_business_managers(self.lead, [gone.pk])
        count = BusinessManager.objects.count()
        self.client.force_login(self.lead)
        response = self.client.post("/en/admin/adops/businessmanager/add/", {"name": "Old", "external_id": "2"})
        self.assertEqual(response.status_code, 200)  # the form again, with the name taken
        self.assertEqual(BusinessManager.objects.count(), count)
        gone.refresh_from_db()
        self.assertTrue(gone.is_deleted)

    def test_the_menu(self):
        from leadshub.navigation import menu_for

        def labels(user):
            return {str(item["label"]) for _, items in menu_for(user) for item in items}

        self.assertTrue({"Ad accounts", "Business Managers", "Relaunches"} <= labels(self.lead))
        self.assertIn("Ad accounts", labels(self.buyer))
        for user in (self.owner, self.content):
            self.assertNotIn("Ad accounts", labels(user))


class DemoTests(TestCase):
    def test_the_demo_accounts_meet_the_minimum(self):
        from .demo import seed_ad_accounts

        seed_ad_accounts()
        seed_ad_accounts()  # idempotent
        self.assertEqual(AdAccount.objects.count(), 16)
        self.assertFalse(selectors.spread().below_minimum)
        for account in AdAccount.objects.all():
            account.full_clean()


class AccountCopyMigrationTests(TransactionTestCase):
    """campaigns 0008 to 0010 copy the free-text ad accounts into ``adops.AdAccount`` (ROADMAP M9).

    Rows are written and migrated in one transaction, as in
    ``campaigns.tests.ChannelsMigrationTests``, to take the "pending trigger
    events" path.
    """

    before = [("campaigns", "0007_campaign_pools"), ("adops", "0001_initial")]
    after = [("campaigns", "0010_relaunches")]

    def setUp(self):
        from django.db import connection

        self.connection = connection
        self.old_apps = self._migrate(self.before)
        self.addCleanup(self._migrate, None)

    def _migrate(self, targets):
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(self.connection)
        executor.loader.build_graph()
        executor.migrate(targets or executor.loader.graph.leaf_nodes())
        return executor.loader.project_state(targets).apps if targets else None

    def _make_rows(self, apps):
        Office = apps.get_model("accounts", "BrokerOffice")
        Campaign = apps.get_model("campaigns", "Campaign")
        PlatformCampaign = apps.get_model("campaigns", "PlatformCampaign")
        office = Office.objects.create(company_name="Nour Realty")
        rows = [("meta", "act_1234567890", "1"), ("meta", "act_1234567890", "2"), ("google", "123-456-7890", "3")]
        for channel, account, external_id in rows:
            campaign = Campaign.objects.create(office=office, status="live", channel=channel,
                                               budget_kind="daily", budget_usd=Decimal("30"))
            PlatformCampaign.objects.create(
                request=campaign, channel=channel, ad_account_id=account, external_id=external_id,
                budget_kind="daily", created_at=timezone.now() - datetime.timedelta(days=1),
            )

    def test_the_accounts_are_copied_and_linked(self):
        with transaction.atomic():
            self._make_rows(self.old_apps)
            new = self._migrate(self.after)
        AdAccount_ = new.get_model("adops", "AdAccount")
        PlatformCampaign = new.get_model("campaigns", "PlatformCampaign")
        self.assertEqual(
            sorted(AdAccount_.objects.values_list("channel", "external_id", "health")),
            [("google", "123-456-7890", "healthy"), ("meta", "act_1234567890", "healthy")],
        )
        self.assertEqual(
            sorted(PlatformCampaign.objects.values_list("external_id", "ad_account__external_id")),
            [("1", "act_1234567890"), ("2", "act_1234567890"), ("3", "123-456-7890")],
        )

    def test_it_reverses(self):
        with transaction.atomic():
            self._make_rows(self.old_apps)
            self._migrate(self.after)
            old = self._migrate(self.before)
        PlatformCampaign = old.get_model("campaigns", "PlatformCampaign")
        self.assertEqual(
            sorted(PlatformCampaign.objects.values_list("external_id", "ad_account_id")),
            [("1", "act_1234567890"), ("2", "act_1234567890"), ("3", "123-456-7890")],
        )


class MetaTokenTests(TestCase):
    """US-META-01: a Business Manager keeps its Facebook Login token, encrypted (FR-6.10)."""

    TOKEN = "EAAB-secret-token-1234"

    def _manager(self):
        bm = BusinessManager(name="Main BM", external_id="555")
        bm.set_token(self.TOKEN)
        bm.token_status = BusinessManager.TokenStatus.VALID
        bm.save()
        return bm

    def test_token_is_encrypted_at_rest(self):
        bm = self._manager()
        stored = BusinessManager.objects.values_list("token_ciphertext", flat=True).get(pk=bm.pk)
        self.assertNotIn(self.TOKEN, stored)
        self.assertEqual(BusinessManager.objects.get(pk=bm.pk).get_token(), self.TOKEN)

    def test_only_the_last_four_characters_are_shown(self):
        bm = self._manager()
        self.assertEqual(bm.token_hint, "1234")
        self.assertEqual(bm.masked_token, "••••1234")
        self.assertNotIn(self.TOKEN, str(bm))
        self.assertNotIn(self.TOKEN, repr(bm))

    def test_old_keys_still_decrypt_after_rotation(self):
        from cryptography.fernet import Fernet
        from django.conf import settings

        bm = self._manager()
        with override_settings(META_TOKEN_KEYS=[Fernet.generate_key().decode(), *settings.META_TOKEN_KEYS]):
            self.assertEqual(BusinessManager.objects.get(pk=bm.pk).get_token(), self.TOKEN)

    def test_a_manager_added_by_hand_has_no_token(self):
        bm = BusinessManager.objects.create(name="Typed in")
        self.assertEqual(bm.token_status, BusinessManager.TokenStatus.NONE)
        self.assertFalse(bm.has_valid_token)
        self.assertEqual(bm.masked_token, "")

    def test_only_a_valid_token_counts(self):
        bm = self._manager()
        self.assertTrue(bm.has_valid_token)
        bm.token_status = BusinessManager.TokenStatus.INVALID
        self.assertFalse(bm.has_valid_token)

    def test_two_managers_cannot_share_a_meta_id(self):
        from django.db import IntegrityError

        BusinessManager.objects.create(name="One", external_id="777")
        BusinessManager.objects.create(name="Blank one")
        BusinessManager.objects.create(name="Blank two")  # several without an ID are fine
        with self.assertRaises(IntegrityError), transaction.atomic():
            BusinessManager.objects.create(name="Two", external_id="777")

    def test_deleted_managers_are_set_apart(self):
        bm = BusinessManager.objects.create(name="Old", deleted_at=timezone.now())
        self.assertNotIn(bm, BusinessManager.objects.alive())
        self.assertIn(bm, BusinessManager.objects.deleted())
        self.assertTrue(bm.is_deleted)

    def test_an_ad_account_keeps_its_currency(self):
        account = make_ad_account(currency="EGP")
        self.assertEqual(AdAccount.objects.get(pk=account.pk).currency, "EGP")


class LoadMetaAdAccountsTests(TestCase):
    """US-META-01, FR-6.10: Connect/Reconnect with Facebook loads the business's ad accounts."""

    def setUp(self):
        from ad_channels.test_utils import account

        self.account = account
        self.bm = BusinessManager.objects.create(name="Main BM", external_id="555")

    def load(self, *accounts, manager=None):
        return services.load_meta_ad_accounts(manager or self.bm, list(accounts))

    def test_reconnect_brings_back_deleted_accounts_meta_lists(self):
        listed = make_ad_account(external_id="act_1", business_manager=self.bm, health=Health.DISABLED)
        unlisted = make_ad_account(external_id="act_2", business_manager=self.bm)
        for gone in (listed, unlisted):
            soft_delete(gone)
        result = self.load(self.account("act_1", name="Back"))
        self.assertEqual((result.created, result.updated, result.restored), (0, 1, 1))
        listed.refresh_from_db()
        unlisted.refresh_from_db()
        self.assertFalse(listed.is_deleted)
        self.assertEqual((listed.name, listed.health), ("Back", Health.DISABLED))  # health is kept
        self.assertTrue(unlisted.is_deleted)

    def test_new_accounts_are_created_under_the_manager(self):
        result = self.load(self.account("act_1", name="One", currency="EGP"), self.account("act_2"))
        self.assertEqual((result.created, result.updated, result.skipped), (2, 0, 0))
        one = AdAccount.objects.get(external_id="act_1")
        self.assertEqual(
            (one.channel, one.name, one.currency, one.business_manager, one.health),
            ("meta", "One", "EGP", self.bm, Health.HEALTHY),
        )

    def test_an_inactive_account_is_created_disabled_without_a_health_change(self):
        self.load(self.account("act_1", status=2))
        one = AdAccount.objects.get(external_id="act_1")
        self.assertEqual(one.health, Health.DISABLED)
        self.assertFalse(HealthChange.objects.exists())
        self.assertFalse(ReviewTask.objects.exists())

    def test_a_long_name_is_cut_to_fit(self):
        self.load(self.account("act_1", name="N" * 300))
        self.assertEqual(len(AdAccount.objects.get().name), 100)

    def test_loading_again_updates_name_and_currency_but_not_health(self):
        self.load(self.account("act_1", name="Old", currency="USD"))
        AdAccount.objects.update(health=Health.DISABLED)
        result = self.load(self.account("act_1", name="New", currency="EGP", status=1))
        self.assertEqual((result.created, result.updated, result.skipped), (0, 1, 0))
        one = AdAccount.objects.get()
        self.assertEqual((one.name, one.currency, one.health), ("New", "EGP", Health.DISABLED))

    def test_an_account_shared_here_but_kept_by_another_manager_stays(self):
        from ad_channels.meta_ads.client import SHARED

        other = BusinessManager.objects.create(name="Owner BM", external_id="777")
        kept = make_ad_account(external_id="act_1", business_manager=other, name="Theirs")
        result = self.load(self.account("act_1", name="Shared name", ownership=SHARED))
        self.assertEqual((result.created, result.updated, result.skipped), (0, 0, 1))
        kept.refresh_from_db()
        self.assertEqual((kept.business_manager, kept.name), (other, "Theirs"))

    def test_an_account_this_business_owns_moves_here(self):
        other = BusinessManager.objects.create(name="Old BM", external_id="777")
        moved = make_ad_account(external_id="act_1", business_manager=other)
        result = self.load(self.account("act_1", name="Ours"))
        self.assertEqual(result.updated, 1)
        moved.refresh_from_db()
        self.assertEqual((moved.business_manager, moved.name), (self.bm, "Ours"))

    def test_a_shared_account_without_a_manager_moves_here(self):
        from ad_channels.meta_ads.client import SHARED

        AdAccount.objects.bulk_create([AdAccount(channel="meta", external_id="act_1")])  # no manager
        self.load(self.account("act_1", ownership=SHARED))
        self.assertEqual(AdAccount.objects.get().business_manager, self.bm)

    def test_accounts_meta_no_longer_lists_and_google_accounts_are_left_alone(self):
        mine = make_ad_account(external_id="act_9", business_manager=self.bm, name="Kept")
        google = make_ad_account("google", external_id="123-456-7890", name="Search")
        self.load(self.account("act_1"))
        self.assertEqual(AdAccount.objects.count(), 3)
        mine.refresh_from_db()
        google.refresh_from_db()
        self.assertEqual((mine.name, mine.health, google.name), ("Kept", Health.HEALTHY, "Search"))
