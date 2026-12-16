"""The review queue, its 4-hour SLA, escalation and briefs (SRS §4.1, FR-6.1, FR-6.2, FR-6.7; ROADMAP M4)."""

import datetime
import json
from unittest import mock
import re
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.utils import timezone, translation
from djust.testing import LiveViewTestClient

from accounts.roles import Role
from accounts.test_utils import make_office, make_user
from adops.test_utils import make_ad_account
from campaigns import services as campaign_services
from campaigns.models import BudgetKind, Campaign, Channel, ConnectedAccount, Destination, Platform, Status
from campaigns.models import PlatformCampaign, TargetKind
from catalog.models import AudiencePreset
from creatives.test_utils import TemporaryUploadsMixin, make_creative, make_project

from . import briefs, selectors, services
from .models import NEAR_BREACH, SLA, Brief, ImmutableBrief, Kind, ReviewTask, TaskStatus, format_countdown

HOUR = datetime.timedelta(hours=1)
MINUTE = datetime.timedelta(minutes=1)


class _PageRequests(RequestFactory):
    def __init__(self, path, **defaults):
        super().__init__(**defaults)
        self.page_path = path

    def get(self, path, *args, **kwargs):
        return super().get(self.page_path, *args, **kwargs)


def live(view_class, user, path, **params):
    client = LiveViewTestClient(view_class, user=user, request_factory=_PageRequests(path))
    return client.mount(**params)


class ReviewSetup(TemporaryUploadsMixin, TestCase):
    """An office with a campaign sent to review, the internal roles, and a rival office."""

    def setUp(self):
        self.enterContext(translation.override("en"))
        self.office = make_office("Nour Realty", wallet_balance_usd=Decimal("3180"), spend_tier="gold")
        self.owner = make_user("owner", Role.BROKER_OWNER, office=self.office, email="owner@nour.test")
        self.member = make_user("sara", Role.BROKER_TEAM_MEMBER, office=self.office, email="sara@nour.test")
        self.rival_office = make_office("Cairo Homes")
        self.rival = make_user("rival", Role.BROKER_OWNER, office=self.rival_office, email="r@cairo.test")

        self.buyer = make_user("buyer", Role.MEDIA_BUYER, email="buyer@lh.test", first_name="Mona")
        self.buyer2 = make_user("buyer2", Role.MEDIA_BUYER, email="buyer2@lh.test")
        self.lead = make_user("lead", Role.MEDIA_BUYER, Role.MEDIA_BUYING_LEAD, email="lead@lh.test")
        self.admin = make_user("platform", Role.PLATFORM_ADMIN, email="admin@lh.test")
        self.content = make_user("content", Role.CONTENT_MANAGER, email="content@lh.test")
        self.finance = make_user("finance", Role.FINANCE_MANAGER, email="finance@lh.test")

        self.project = make_project("O West", area="6th of October", developer="Orascom")
        self.creative = make_creative("O West launch", project=self.project, offer="5% DP · 10-yr plan")
        self.audience = AudiencePreset.objects.create(
            name_en="October buyers", area=self.project.area,
            meta_interests="Real estate\nCompounds\n", lookalike_source="closed_won_1pct",
            geo_targeting="6th of October + 15km",
        )
        # ROADMAP M9: campaigns run on the platform's healthy ad accounts.
        self.account = make_ad_account(external_id="act_1234567890")
        self.campaign = self.sent_campaign()
        self.task = ReviewTask.objects.get(campaign=self.campaign)

    @property
    def IDS(self):
        return {"external_id": "120210000000001", "ad_account": str(self.account.pk)}

    def ready_campaign(self, office=None, **fields):
        office = office or self.office
        fields.setdefault("destination", Destination.DARK_PAGE)
        fields.setdefault("audience", self.audience)
        fields.setdefault("target_kind", TargetKind.PROJECT)
        fields.setdefault("project", self.project)
        fields.setdefault("developer", self.project.developer)
        fields.setdefault("area", self.project.area)
        campaign = Campaign.objects.create(
            office=office, budget_kind=BudgetKind.DAILY, budget_usd=Decimal("30"),
            starts_on=timezone.localdate() + datetime.timedelta(days=1), **fields,
        )
        campaign.creatives.add(self.creative)
        return campaign

    def sent_campaign(self, office=None, **fields):
        """A complete campaign sent to review the way a broker sends it (Run)."""
        campaign = self.ready_campaign(office, **fields)
        owner = self.owner if office is None else self.rival
        return campaign_services.run_campaign(actor=owner, campaign_id=campaign.pk)

    def refresh(self):
        self.task.refresh_from_db()
        self.campaign.refresh_from_db()


class OpeningTests(ReviewSetup):
    def test_run_opens_a_task_due_in_four_hours(self):
        self.assertEqual(self.task.kind, Kind.NEW_CAMPAIGN)
        self.assertEqual(self.task.status, TaskStatus.OPEN)
        self.assertEqual(self.task.due_at - self.task.created_at, SLA)
        self.assertEqual(SLA, datetime.timedelta(hours=4))
        self.assertRegex(self.task.code, r"^TSK-\d{4}$")
        self.assertEqual(self.campaign.status, Status.AI_BUILDING)

    def test_sending_again_opens_a_new_task(self):
        services.reject(actor=self.buyer, task_id=self.task.pk, reasons="Use a brighter image.")
        campaign_services.run_campaign(actor=self.owner, campaign_id=self.campaign.pk)
        tasks = list(ReviewTask.objects.filter(campaign=self.campaign).order_by("pk"))
        self.assertEqual([t.status for t in tasks], [TaskStatus.REJECTED, TaskStatus.OPEN])
        self.assertEqual(tasks[1].kind, Kind.CAMPAIGN_RESENT)

    def test_only_one_open_task_per_campaign(self):
        again = services.open_campaign_task(self.campaign)
        self.assertEqual(again.pk, self.task.pk)
        self.assertEqual(ReviewTask.objects.filter(campaign=self.campaign).count(), 1)


class SlaTests(ReviewSetup):
    """FR-6.7 with a controlled clock."""

    def test_countdown_near_breach_and_breach(self):
        opened = self.task.created_at
        self.assertEqual(self.task.time_left(opened), SLA)
        self.assertFalse(self.task.is_near_breach(opened + 2 * HOUR))
        self.assertTrue(self.task.is_near_breach(opened + 3 * HOUR))
        self.assertFalse(self.task.is_breached(opened + 3 * HOUR))
        self.assertTrue(self.task.is_breached(opened + SLA))
        self.assertEqual(NEAR_BREACH, HOUR)

    def test_countdown_text(self):
        self.assertEqual(format_countdown(datetime.timedelta(hours=2, minutes=41, seconds=7)), "2:41:07")
        self.assertEqual(format_countdown(-datetime.timedelta(minutes=12, seconds=5)), "-0:12:05")

    def test_counts_follow_the_clock(self):
        late = self.sent_campaign()
        ReviewTask.objects.filter(campaign=late).update(due_at=timezone.now() - MINUTE)
        now = self.task.created_at + 3 * HOUR + 30 * MINUTE
        counts = selectors.counts(user=self.buyer, now=now)
        self.assertEqual(counts["open"], 2)
        self.assertEqual(counts["breached"], 1)
        self.assertEqual(counts["near_breach"], 1)
        near = selectors.open_tasks(show=selectors.Show.NEAR_BREACH, now=self.task.created_at)
        self.assertEqual([t.campaign_id for t in near], [late.pk])

    def test_median_decision_time(self):
        opened = self.task.created_at
        services.approve(actor=self.buyer, task_id=self.task.pk, now=opened + 30 * MINUTE)
        slow = ReviewTask.objects.get(campaign=self.sent_campaign())
        services.reject(actor=self.buyer, task_id=slow.pk, reasons="No.", now=slow.created_at + 5 * HOUR)
        stats = selectors.decision_stats(now=slow.created_at + 6 * HOUR)
        self.assertEqual(stats["decided"], 2)
        self.assertEqual(stats["median_minutes"], round((30 + 300) / 2))
        self.assertEqual(stats["within_sla_percent"], 50)
        slow.refresh_from_db()
        self.assertFalse(slow.met_sla)

    def test_silver_and_higher_offices_are_listed_first(self):
        """ROADMAP Q13(c), CONFIRM."""
        bronze = make_office("Bronze Brokers")
        make_user("bronze", Role.BROKER_OWNER, office=bronze)
        bronze_campaign = self.ready_campaign(bronze)
        bronze_campaign.submit()
        bronze_task = services.open_campaign_task(bronze_campaign, now=self.task.created_at - HOUR)
        order = [t.pk for t in selectors.open_tasks()]
        self.assertEqual(order, [self.task.pk, bronze_task.pk])  # gold first, though due later


class EscalationTests(ReviewSetup):
    """Near breach goes to the people who assign tasks, once (FR-6.7, ROADMAP Q13(b), Q20)."""

    def escalate(self, now):
        with self.captureOnCommitCallbacks(execute=True):
            return services.escalate_near_breach(now=now)

    def test_escalates_once_when_an_hour_is_left(self):
        opened = self.task.created_at
        self.assertEqual(self.escalate(opened + 2 * HOUR), 0)
        self.assertEqual(len(mail.outbox), 0)

        self.assertEqual(self.escalate(opened + 3 * HOUR + MINUTE), 1)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(set(message.to), {"lead@lh.test", "admin@lh.test"})  # assign_campaign_tasks
        self.assertIn(self.task.code, message.body)
        self.assertIn("Nour Realty", message.body)
        self.assertIn(f"{settings.SITE_BASE_URL}/en/back-office/queue/?show=near_breach", message.body)
        self.assertIn(self.task.code, message.alternatives[0][0])

        self.assertEqual(self.escalate(opened + 3 * HOUR + 2 * MINUTE), 0)  # not twice
        self.assertEqual(len(mail.outbox), 1)
        self.task.refresh_from_db()
        self.assertIsNotNone(self.task.escalated_at)

    def test_a_decided_task_is_not_escalated(self):
        services.approve(actor=self.buyer, task_id=self.task.pk)
        self.assertEqual(self.escalate(self.task.created_at + 5 * HOUR), 0)

    def test_escalation_is_scheduled_every_minute(self):
        from django_q.models import Schedule

        from leadshub.jobs import PREFIX, SCHEDULES

        self.assertEqual(
            SCHEDULES["review SLA escalation"]["func"], "reviews.services.escalate_near_breach"
        )
        # Written by post_migrate when the test database was made.
        schedule = Schedule.objects.get(name=PREFIX + "review SLA escalation")
        self.assertEqual((schedule.func, schedule.schedule_type, schedule.minutes),
                         ("reviews.services.escalate_near_breach", Schedule.MINUTES, 1))
        self.assertEqual(schedule.repeats, -1)

    def test_the_scheduler_calls_it_without_arguments(self):
        """django-q2 runs a schedule's function with no arguments."""
        ReviewTask.objects.filter(pk=self.task.pk).update(due_at=timezone.now() + 30 * MINUTE)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(services.escalate_near_breach(), 1)
        self.assertEqual(len(mail.outbox), 1)


class AssignmentTests(ReviewSetup):
    def test_the_lead_assigns_and_reassigns(self):
        services.assign(actor=self.lead, task_id=self.task.pk, assignee_id=self.buyer.pk)
        self.refresh()
        self.assertEqual(self.task.assigned_to, self.buyer)
        services.assign(actor=self.lead, task_id=self.task.pk, assignee_id=None)
        self.refresh()
        self.assertIsNone(self.task.assigned_to)

    def test_only_people_who_review_can_be_assigned(self):
        for person in (self.content, self.finance, self.owner):
            with self.subTest(person=person.username), self.assertRaises(ValidationError):
                services.assign(actor=self.lead, task_id=self.task.pk, assignee_id=person.pk)

    def test_assigning_needs_its_capability(self):
        for actor in (self.buyer, self.content, self.owner):
            with self.subTest(actor=actor.username), self.assertRaises(PermissionDenied):
                services.assign(actor=actor, task_id=self.task.pk, assignee_id=self.buyer.pk)

    def test_a_buyer_takes_a_free_task_but_not_someone_elses(self):
        services.take(actor=self.buyer, task_id=self.task.pk)
        self.refresh()
        self.assertEqual(self.task.assigned_to, self.buyer)
        with self.assertRaises(ValidationError):
            services.take(actor=self.buyer2, task_id=self.task.pk)


class DecisionTests(ReviewSetup):
    def test_approving_writes_the_brief_and_waits_for_launch(self):
        services.approve(actor=self.buyer, task_id=self.task.pk)
        self.refresh()
        self.assertEqual(self.task.status, TaskStatus.APPROVED)
        self.assertEqual(self.task.decided_by, self.buyer)
        self.assertEqual(self.task.assigned_to, self.buyer)  # deciding a free task takes it
        self.assertEqual(self.campaign.status, Status.AI_BUILDING)  # ROADMAP Q12
        self.assertTrue(self.task.awaiting_deployment)
        self.assertEqual(self.task.brief.brief_id, f"BRIEF-{self.task.code}")
        with self.assertRaises(ValidationError):
            services.approve(actor=self.buyer, task_id=self.task.pk)  # decided once

    def test_a_task_assigned_to_someone_else_is_refused_but_the_lead_may(self):
        services.assign(actor=self.lead, task_id=self.task.pk, assignee_id=self.buyer.pk)
        with self.assertRaises(PermissionDenied):
            services.approve(actor=self.buyer2, task_id=self.task.pk)
        with self.assertRaises(PermissionDenied):
            services.reject(actor=self.buyer2, task_id=self.task.pk, reasons="x")
        services.approve(actor=self.lead, task_id=self.task.pk)

    def test_deciding_needs_its_capability(self):
        for actor in (self.content, self.finance, self.owner, self.member):
            for action, extra in ((services.approve, {}), (services.reject, {"reasons": "x"}),
                                  (services.take, {})):
                with self.subTest(actor=actor.username, action=action.__name__), \
                        self.assertRaises(PermissionDenied):
                    action(actor=actor, task_id=self.task.pk, **extra)

    def test_rejecting_sends_the_reasons_to_the_office_only(self):
        with self.assertRaises(ValidationError):
            services.reject(actor=self.buyer, task_id=self.task.pk, reasons="   ")
        with self.captureOnCommitCallbacks(execute=True):
            services.reject(actor=self.buyer, task_id=self.task.pk, reasons="Use the 5% offer image.")
        self.refresh()
        self.assertEqual(self.task.status, TaskStatus.REJECTED)
        self.assertEqual(self.campaign.status, Status.NEEDS_CHANGES)
        self.assertEqual(self.campaign.change_reasons, "Use the 5% offer image.")
        self.assertFalse(hasattr(self.task, "brief") and Brief.objects.filter(task=self.task).exists())

        # Emailed to who can run the office's campaigns, nobody else.
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["owner@nour.test"])
        self.assertIn(self.campaign.code, mail.outbox[0].subject)
        self.assertIn("Use the 5% offer image.", mail.outbox[0].body)
        self.assertIn(f"{settings.SITE_BASE_URL}/en/portal/campaigns/{self.campaign.pk}/", mail.outbox[0].body)

        # The broker sees them on the campaign page; another office can't open it.
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(f"/en/portal/campaigns/{self.campaign.pk}/"), "Use the 5% offer image.")
        self.client.force_login(self.rival)
        response = self.client.get(f"/en/portal/campaigns/{self.campaign.pk}/")
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("5% offer image", response.content.decode())

    def test_the_broker_can_edit_and_send_again(self):
        services.reject(actor=self.buyer, task_id=self.task.pk, reasons="Change the audience.")
        self.campaign.refresh_from_db()
        self.assertTrue(self.campaign.is_editable)


class CreateCampaignTests(ReviewSetup):
    """ROADMAP Q30: the media buyer creates the campaign from the approved request."""

    def test_creating_the_campaign_makes_the_request_live(self):
        with self.assertRaises(ValidationError):  # not approved yet
            services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        services.approve(actor=self.buyer, task_id=self.task.pk)
        with self.assertRaises(ValidationError) as caught:
            services.create_campaign(actor=self.buyer, task_id=self.task.pk, external_id="12ab",
                                     ad_account="x", network_campaign_id="nope")
        self.assertEqual(set(caught.exception.error_dict), {"external_id", "ad_account", "network_campaign_id"})
        with self.assertRaises(PermissionDenied):  # the task is buyer's
            services.create_campaign(actor=self.buyer2, task_id=self.task.pk, **self.IDS)
        with self.assertRaises(PermissionDenied):  # no review capability
            services.create_campaign(actor=self.owner, task_id=self.task.pk, **self.IDS)

        services.create_campaign(actor=self.buyer, task_id=self.task.pk, network_campaign_id="120200000000009",
                                 **self.IDS)
        self.refresh()
        self.assertEqual(self.campaign.status, Status.LIVE)
        record = PlatformCampaign.objects.get(request=self.campaign)
        self.assertEqual(
            (record.channel, record.external_id, record.network_campaign_id, record.ad_account.external_id),
            ("meta", "120210000000001", "120200000000009", "act_1234567890"),
        )
        self.assertEqual((record.budget_kind, record.budget_cap_usd), ("daily", Decimal("25.86")))
        self.assertEqual(record.created_by, self.buyer)
        self.assertEqual(self.task.deployed_by, self.buyer)
        self.assertFalse(self.task.awaiting_deployment)
        with self.assertRaises(ValidationError):  # once
            services.create_campaign(actor=self.buyer, task_id=self.task.pk,
                                     external_id="120210000000002", ad_account=str(self.account.pk))
        self.assertEqual(PlatformCampaign.objects.count(), 1)

    def test_a_routing_id_belongs_to_one_campaign(self):
        services.approve(actor=self.buyer, task_id=self.task.pk)
        services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        other = ReviewTask.objects.get(campaign=self.sent_campaign())
        services.approve(actor=self.buyer, task_id=other.pk)
        with self.assertRaises(ValidationError) as caught:
            services.create_campaign(actor=self.buyer, task_id=other.pk, **self.IDS)
        self.assertIn("external_id", caught.exception.error_dict)
        other.refresh_from_db()
        self.assertTrue(other.awaiting_deployment)  # nothing was saved
        self.assertEqual(other.campaign.status, Status.AI_BUILDING)

    def test_the_broker_never_sees_the_campaign_or_the_ad_spend(self):
        services.approve(actor=self.buyer, task_id=self.task.pk)
        services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        self.client.force_login(self.owner)
        html = self.client.get(f"/en/portal/campaigns/{self.campaign.pk}/").content.decode()
        self.assertIn("$32.59", html)  # the most charged: media cost + service fee
        for secret in ("25.86", "act_1234567890", "120210000000001"):
            self.assertNotIn(secret, html)
        self.assertNotEqual(self.client.get("/en/admin/campaigns/platformcampaign/").status_code, 200)

    def test_who_sees_the_campaigns_in_the_admin(self):
        services.approve(actor=self.buyer, task_id=self.task.pk)
        services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        url = "/en/admin/campaigns/platformcampaign/"
        for user in (self.buyer, self.lead, self.admin, self.finance):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertContains(self.client.get(url), "120210000000001")
        self.client.force_login(self.content)  # internal, but may not see ad spend
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        record = PlatformCampaign.objects.get()
        change = self.client.get(f"{url}{record.pk}/change/")
        self.assertEqual(change.status_code, 200)
        self.assertNotContains(change, 'name="external_id"')  # read only

    def test_create_campaign_queues_routing_for_waiting_leads(self):
        """Leads that arrived before the campaign was recorded are routed once it is (FR-7.6)."""
        from unittest import mock

        services.approve(actor=self.buyer, task_id=self.task.pk)
        with mock.patch("campaigns.services.enqueue") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        enqueue.assert_called_once_with("leads.tasks.route_waiting", "meta", "120210000000001")

    def test_task_page_shows_the_cap_and_the_campaign(self):
        services.approve(actor=self.buyer, task_id=self.task.pk)
        self.client.force_login(self.buyer)
        url = f"/en/back-office/queue/{self.task.pk}/"
        html = self.client.get(url).content.decode()
        self.assertIn("$25.86", html)
        self.assertIn('dj-submit="create_campaign"', html)
        self.assertIn('name="network_campaign_id"', html)  # Meta only
        services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        html = self.client.get(url).content.decode()
        self.assertNotIn('dj-submit="create_campaign"', html)
        self.assertIn("act_1234567890", html)


def _srs_example_brief():
    text = (Path(settings.BASE_DIR) / "docs" / "SRS.md").read_text()
    block = text.split("Example brief:", 1)[1]
    return json.loads(re.search(r"```json\n(.*?)\n```", block, re.S).group(1))


class BriefTests(ReviewSetup):
    def approve(self, task=None):
        task = task or self.task
        services.approve(actor=self.buyer, task_id=task.pk)
        return Brief.objects.get(task=task).content

    def assert_has_keys(self, example, brief, path="brief"):
        for key, value in example.items():
            with self.subTest(key=f"{path}.{key}"):
                self.assertIn(key, brief)
            if isinstance(value, dict) and isinstance(brief.get(key), dict):
                self.assert_has_keys(value, brief[key], f"{path}.{key}")
            if isinstance(value, list) and value and isinstance(value[0], dict):
                self.assertTrue(brief[key], f"{path}.{key} is empty")
                self.assert_has_keys(value[0], brief[key][0], f"{path}.{key}[0]")

    def test_every_key_of_the_srs_example(self):
        brief = self.approve()
        self.assert_has_keys(_srs_example_brief(), brief)

    def test_values(self):
        brief = self.approve()
        code = self.campaign.code
        self.assertEqual(brief["brief_id"], f"BRIEF-{self.task.code}")
        self.assertEqual(brief["leadshub_campaign_id"], code)
        self.assertEqual(brief["client"], {"name": "Nour Realty", "wallet_balance_usd": 3180, "tier": "Gold"})
        campaign = brief["campaign"]
        self.assertEqual(
            (campaign["type"], campaign["developer"], campaign["project"], campaign["area"]),
            ("specific", "Orascom", "O West", "6th of October"),
        )
        self.assertEqual(campaign["destination"], "platform_dark_page")
        self.assertIsNone(campaign["identity"])
        # ROADMAP Q2: the platform cap, the broker's $30 ÷ 1.16, not the $30 itself.
        self.assertEqual(campaign["budget"], {"mode": "daily", "amount_usd": 25.86})
        self.assertEqual(brief["meta"]["set_adset_name_to"], code)
        self.assertEqual(brief["meta"]["special_ad_categories"], ["HOUSING"])
        self.assertEqual(brief["audience"]["meta_interests"], ["Real estate", "Compounds"])
        self.assertTrue(brief["audience"]["no_age_gender_limits"])
        self.assertNotIn("age", json.dumps(brief["audience"]).replace("no_age_gender_limits", ""))
        self.assertEqual(brief["creatives"][0]["id"], self.creative.code)
        self.assertEqual(brief["creatives"][0]["open_path"], self.creative.file.url)
        self.assertEqual(brief["routing"]["mode"], "weighted_by_budget")
        self.assertRegex(brief["generated_at"], r"\+02:00$|\+03:00$")  # Cairo time

    def test_own_instagram_and_google(self):
        account = ConnectedAccount.objects.create(office=self.office, platform=Platform.INSTAGRAM,
                                                  handle="@nour.realty")
        own = ReviewTask.objects.get(campaign=self.sent_campaign(
            destination=Destination.OWN_ACCOUNT, connected_account=account))
        brief = self.approve(own)
        self.assertEqual(brief["campaign"]["destination"], "client_instagram")
        self.assertEqual(brief["campaign"]["identity"], "@nour.realty")
        self.assertEqual(brief["routing"]["mode"], "direct")

        google = ReviewTask.objects.get(campaign=self.sent_campaign(
            channel=Channel.GOOGLE, destination=Destination.LANDING_PAGE))
        brief = self.approve(google)
        self.assertNotIn("meta", brief)
        self.assertEqual(brief["google"]["routing_key"], "campaign_id")
        self.assertEqual(brief["campaign"]["destination"], "platform_landing_page")

    def test_a_brief_never_changes(self):
        self.approve()
        brief = Brief.objects.get(task=self.task)
        brief.content = {}
        with self.assertRaises(ImmutableBrief):
            brief.save()
        with self.assertRaises(ImmutableBrief):
            brief.delete()

    def test_build_is_pure(self):
        self.assertEqual(briefs.build(self.task, timezone.now())["brief_id"], f"BRIEF-{self.task.code}")
        self.assertFalse(Brief.objects.exists())


class CreativeFilesTests(ReviewSetup):
    def test_reviewers_open_creative_files(self):
        from creatives.services import may_open_file

        name = self.creative.file.name
        self.assertTrue(may_open_file(self.buyer, name))
        self.assertTrue(may_open_file(self.lead, name))
        self.assertFalse(may_open_file(self.finance, name))


class PageTests(ReviewSetup):
    def get(self, user, url, status=200):
        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, status, url)
        return response.content.decode()

    def test_who_opens_the_queue(self):
        url = "/en/back-office/queue/"
        for user in (self.buyer, self.lead, self.admin):
            with self.subTest(user=user.username):
                self.assertIn(self.task.code, self.get(user, url))
        for user in (self.content, self.finance, self.owner):
            with self.subTest(user=user.username):
                self.get(user, url, status=403)
                self.get(user, f"/en/back-office/queue/{self.task.pk}/", status=403)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_queue_filters(self):
        other = ReviewTask.objects.get(campaign=self.sent_campaign())
        services.assign(actor=self.lead, task_id=other.pk, assignee_id=self.buyer.pk)
        mine = self.get(self.buyer, "/en/back-office/queue/?show=mine")
        listed = mine.split('id="open-heading"', 1)[1]
        self.assertIn(other.code, listed)
        self.assertNotIn(self.task.code, listed)
        free = self.get(self.buyer, "/en/back-office/queue/?show=unassigned").split('id="open-heading"', 1)[1]
        self.assertIn(self.task.code, free)
        self.assertNotIn(other.code, free)
        self.assertIn(f'data-countdown="{self.task.due_iso}"', mine + free)

        client = live(_queue_view(), self.buyer, "/en/back-office/queue/")
        client.send_event("set_show", value="near_breach")
        client.assert_state(show="near_breach")
        client.send_event("set_show", value="nonsense")
        client.assert_state(show="")

    def test_task_page_shows_internal_targeting(self):
        html = self.get(self.buyer, f"/en/back-office/queue/{self.task.pk}/")
        self.assertIn("Compounds", html)
        self.assertIn("closed_won_1pct", html)
        self.assertIn('dj-click="approve"', html)
        self.assertIn('dj-submit="reject"', html)
        self.assertNotIn('dj-change="assign"', html)  # buyers don't assign
        self.assertIn('dj-change="assign"', self.get(self.lead, f"/en/back-office/queue/{self.task.pk}/"))
        # A broker never sees the internal targeting.
        broker = self.get(self.owner, f"/en/portal/campaigns/{self.campaign.pk}/")
        self.assertNotIn("closed_won_1pct", broker)

    def test_a_task_assigned_elsewhere_offers_no_decision(self):
        services.assign(actor=self.lead, task_id=self.task.pk, assignee_id=self.buyer.pk)
        html = self.get(self.buyer2, f"/en/back-office/queue/{self.task.pk}/")
        self.assertNotIn('dj-click="approve"', html)
        self.assertIn("assigned to someone else", html)

    def test_handlers_follow_the_rules(self):
        from .views import ReviewTaskView

        url = f"/en/back-office/queue/{self.task.pk}/"
        client = live(ReviewTaskView, self.buyer, url, pk=self.task.pk)
        # Assigning needs assign_campaign_tasks: djust refuses the event.
        self.assertEqual(client.send_event("assign", value=str(self.buyer2.pk))["error"], "Permission denied")

        client.send_event("reject", reasons="")
        self.assertEqual(client.get_state()["error"], "Tell the broker what to change.")
        client.send_event("approve")
        self.refresh()
        self.assertEqual(self.task.status, TaskStatus.APPROVED)

        client.send_event("create_campaign", external_id="abc", ad_account="act_1")
        self.assertIn("external_id", client.get_state()["field_errors"])
        client.send_event("create_campaign", external_id="120210000000001", ad_account=str(self.account.pk))
        self.refresh()
        self.assertEqual(self.campaign.status, Status.LIVE)

        lead = live(ReviewTaskView, self.lead, url, pk=self.sent_campaign_task().pk)
        lead.send_event("assign", value=str(self.buyer2.pk))
        self.assertEqual(lead.view_instance._task.assigned_to, self.buyer2)

    def sent_campaign_task(self):
        return ReviewTask.objects.get(campaign=self.sent_campaign())

    def test_brief_download(self):
        url = f"/en/back-office/queue/{self.task.pk}/brief.json"
        self.get(self.buyer, url, status=404)  # no brief before approval
        services.approve(actor=self.buyer, task_id=self.task.pk)
        self.client.force_login(self.buyer)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(f'filename="BRIEF-{self.task.code}.json"', response["Content-Disposition"])
        self.assertEqual(response.json()["leadshub_campaign_id"], self.campaign.code)
        # In the SRS example's order, though PostgreSQL re-sorts stored keys.
        self.assertEqual(list(response.json())[:4], ["brief_id", "generated_at", "leadshub_campaign_id", "client"])
        self.get(self.owner, url, status=403)
        self.get(self.content, url, status=403)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_arabic_pages(self):
        html = self.get(self.lead, "/ar/back-office/queue/")
        self.assertIn('dir="rtl"', html)
        self.assertIn("قائمة المراجعة", html)
        self.get(self.lead, f"/ar/back-office/queue/{self.task.pk}/")


def _queue_view():
    from .views import ReviewQueueView

    return ReviewQueueView


class DemoTests(ReviewSetup):
    def test_seed_gives_each_status_its_history(self):
        from .demo import seed_reviews

        live_campaign = self.ready_campaign()
        live_campaign.submit()
        live_campaign.go_live()
        seed_reviews(Campaign.objects.all(), self.buyer)
        seed_reviews(Campaign.objects.all(), self.buyer)  # once
        task = ReviewTask.objects.get(campaign=live_campaign)
        self.assertEqual(task.status, TaskStatus.APPROVED)
        self.assertIsNotNone(task.deployed_at)
        self.assertTrue(Brief.objects.filter(task=task).exists())
        self.assertEqual(ReviewTask.objects.filter(campaign=self.campaign).count(), 1)


@override_settings(SITE_BASE_URL="https://leadshub.example")
class SiteUrlTests(ReviewSetup):
    def test_email_links_use_the_site_address(self):
        with self.captureOnCommitCallbacks(execute=True):
            services.escalate_near_breach(now=self.task.due_at)
        self.assertIn("https://leadshub.example/en/back-office/queue/", mail.outbox[0].body)


class ReviewPagesOverTheSocketTests(TemporaryUploadsMixin, TransactionTestCase):
    """The task page through djust's real WebSocket consumer (mount auth, URL id, events)."""

    def setUp(self):
        office = make_office("Nour Realty")
        owner = make_user("owner", Role.BROKER_OWNER, office=office)
        self.buyer = make_user("buyer", Role.MEDIA_BUYER)
        self.content = make_user("content", Role.CONTENT_MANAGER)
        project = make_project("O West", area="6th of October", developer="Orascom")
        creative = make_creative("O West launch", project=project)
        campaign = Campaign.objects.create(
            office=office, target_kind=TargetKind.PROJECT, project=project, developer=project.developer,
            area=project.area, audience=AudiencePreset.objects.create(name_en="October buyers"),
            budget_usd=Decimal("30"), starts_on=timezone.localdate() + datetime.timedelta(days=1),
        )
        campaign.creatives.add(creative)
        campaign_services.run_campaign(actor=owner, campaign_id=campaign.pk)
        self.task = ReviewTask.objects.get(campaign=campaign)

    def socket_for(self, user):
        from channels.testing import WebsocketCommunicator
        from django.test import Client

        from leadshub.asgi import application

        web = Client()
        web.force_login(user)
        cookie = f"sessionid={web.cookies['sessionid'].value}".encode()
        headers = [(b"cookie", cookie), (b"origin", b"http://testserver"), (b"host", b"testserver")]
        return WebsocketCommunicator(application, "/ws/live/", headers=headers)

    async def open(self, user, url):
        from asgiref.sync import sync_to_async

        socket = await sync_to_async(self.socket_for)(user)
        connected, _ = await socket.connect()
        self.assertTrue(connected)
        self.assertEqual((await socket.receive_json_from())["type"], "connect")
        await socket.send_json_to({"type": "mount", "view": "reviews.views.ReviewTaskView", "url": url})
        return socket, await socket.receive_json_from(timeout=5)

    async def test_buyer_approves_on_an_arabic_page(self):
        socket, reply = await self.open(self.buyer, f"/ar/back-office/queue/{self.task.pk}/")
        self.assertEqual(reply["type"], "mount")
        self.assertIn(self.task.code, reply["html"])
        self.assertIn("وافق واكتب الموجز", reply["html"])
        await socket.send_json_to({"type": "event", "event": "approve", "params": {}})
        await socket.receive_json_from(timeout=5)
        task = await ReviewTask.objects.aget(pk=self.task.pk)
        self.assertEqual(task.status, TaskStatus.APPROVED)
        await socket.disconnect()

    async def test_a_role_without_review_is_refused_at_mount(self):
        socket, reply = await self.open(self.content, f"/en/back-office/queue/{self.task.pk}/")
        self.assertEqual(reply, {"type": "error", "error": "Permission denied", "code": "permission_denied"})
        await socket.disconnect()


class PoolTests(ReviewSetup):
    """FR-7.1, FR-7.3: dark-page requests for the same project, audience and creative share one ad set."""

    @property
    def IDS(self):
        return {"external_id": "6001772100000", "ad_account": str(self.account.pk)}

    def approved(self, office=None, **fields):
        campaign = self.sent_campaign(office, **fields)
        task = ReviewTask.objects.get(campaign=campaign)
        services.approve(actor=self.buyer, task_id=task.pk)
        return task

    def test_the_first_request_opens_a_pool_and_the_next_joins_it(self):
        from campaigns.models import CampaignPool

        services.approve(actor=self.buyer, task_id=self.task.pk)
        self.assertTrue(self.campaign.poolable)
        services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        pool = CampaignPool.objects.get()
        self.assertEqual(
            (pool.external_id, pool.ad_account.external_id, pool.project, pool.audience, pool.creative),
            ("6001772100000", "act_1234567890", self.project, self.audience, self.creative),
        )
        self.assertRegex(pool.code, r"^PL-\d{4}$")

        rival_task = self.approved(office=self.rival_office)
        self.assertEqual([p.pk for p in selectors.matching_pools(rival_task.campaign)], [pool.pk])
        services.create_campaign(actor=self.buyer, task_id=rival_task.pk, pool=str(pool.pk))
        rival_record = PlatformCampaign.objects.get(request=rival_task.campaign)
        self.assertEqual(rival_record.pool, pool)
        self.assertEqual((rival_record.external_id, rival_record.ad_account_id), (pool.external_id, pool.ad_account_id))
        self.assertEqual(pool.members.count(), 2)

    def test_only_matching_active_pools_can_be_joined(self):
        from campaigns import services as campaign_services_
        from campaigns.models import CampaignPool, PoolStatus

        services.approve(actor=self.buyer, task_id=self.task.pk)
        services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        pool = CampaignPool.objects.get()
        other_audience = AudiencePreset.objects.create(name_en="Other", area=self.project.area)
        different = self.approved(audience=other_audience)
        self.assertEqual(list(selectors.matching_pools(different.campaign)), [])
        with self.assertRaises(ValidationError) as caught:
            services.create_campaign(actor=self.buyer, task_id=different.pk, pool=str(pool.pk))
        self.assertIn("pool", caught.exception.error_dict)

        campaign_services_.set_pool_status(self.lead, pool.pk, PoolStatus.TERMINATED)
        same = self.approved()
        self.assertEqual(list(selectors.matching_pools(same.campaign)), [])
        with self.assertRaises(ValidationError):
            services.create_campaign(actor=self.buyer, task_id=same.pk, pool=str(pool.pk))
        with self.assertRaises(ValidationError):  # the ended pool keeps its ad set
            services.create_campaign(actor=self.buyer, task_id=same.pk, **self.IDS)

    def test_connected_pages_are_never_pooled(self):
        """FR-7.2."""
        from campaigns.models import CampaignPool

        account = ConnectedAccount.objects.create(
            office=self.office, platform=Platform.FACEBOOK, handle="nour.realty", added_by=self.owner
        )
        own = self.approved(destination=Destination.OWN_ACCOUNT, connected_account=account)
        self.assertFalse(own.campaign.poolable)
        services.create_campaign(actor=self.buyer, task_id=own.pk, external_id="6001000000001", ad_account=str(self.account.pk))
        self.assertIsNone(PlatformCampaign.objects.get(request=own.campaign).pool)
        self.assertFalse(CampaignPool.objects.exists())
        with self.assertRaises(ValidationError):  # a pool can't be named for it either
            services.create_campaign(actor=self.buyer, task_id=self.approved(
                destination=Destination.OWN_ACCOUNT, connected_account=account).pk, pool="1")

    def category(self, office=None, **fields):
        """An approved general campaign: apartments in the project's area, any developer."""
        from catalog.models import UnitType

        fields.setdefault("unit_type", UnitType.objects.get_or_create(name_en="Apartment")[0])
        fields.setdefault("developer", None)
        return self.approved(office, target_kind=TargetKind.CATEGORY, project=None, area=self.project.area, **fields)

    def test_category_campaigns_with_the_same_target_share_a_pool(self):
        """ROADMAP Q21a (decided 2026-12-13): same area, developer, unit type, audience and creative."""
        from campaigns.models import CampaignPool

        first = self.category()
        self.assertTrue(first.campaign.poolable)
        services.create_campaign(actor=self.buyer, task_id=first.pk, **self.IDS)
        pool = CampaignPool.objects.get()
        self.assertEqual(
            (pool.project, pool.developer, pool.area, pool.unit_type),
            (None, None, self.project.area, first.campaign.unit_type),
        )
        self.assertEqual(pool.target_label, f"Apartment · {self.project.area.display_name}")

        rival = self.category(office=self.rival_office)
        self.assertEqual([p.pk for p in selectors.matching_pools(rival.campaign)], [pool.pk])
        services.create_campaign(actor=self.buyer, task_id=rival.pk, pool=str(pool.pk))
        self.assertEqual(PlatformCampaign.objects.get(request=rival.campaign).pool, pool)

        # Another target never matches: a project campaign, or one developer only.
        services.approve(actor=self.buyer, task_id=self.task.pk)
        self.assertEqual(list(selectors.matching_pools(self.task.campaign)), [])
        narrower = self.category(developer=self.project.developer)
        self.assertEqual(list(selectors.matching_pools(narrower.campaign)), [])
        with self.assertRaises(ValidationError):
            services.create_campaign(actor=self.buyer, task_id=narrower.pk, pool=str(pool.pk))

    def test_a_pool_has_a_project_or_a_general_target(self):
        from django.db import IntegrityError, transaction

        from campaigns.models import CampaignPool

        common = {"external_id": "6001000000099", "ad_account": self.account, "audience": self.audience,
                  "creative": self.creative}
        for target in ({"project": self.project, "area": self.project.area}, {}):
            with self.subTest(target=target), self.assertRaises(IntegrityError), transaction.atomic():
                CampaignPool.objects.create(**common, **target)

    def test_pool_status_needs_the_change_permission(self):
        from campaigns import services as campaign_services_
        from campaigns.models import CampaignPool, PoolStatus

        services.approve(actor=self.buyer, task_id=self.task.pk)
        services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        pool = CampaignPool.objects.get()
        with self.assertRaises(PermissionDenied):
            campaign_services_.set_pool_status(self.buyer, pool.pk, PoolStatus.PAUSED)
        campaign_services_.set_pool_status(self.lead, pool.pk, PoolStatus.PAUSED)
        campaign_services_.set_pool_status(self.admin, pool.pk, PoolStatus.ACTIVE)
        campaign_services_.set_pool_status(self.admin, pool.pk, PoolStatus.TERMINATED)
        with self.assertRaises(ValidationError):  # the end is final
            campaign_services_.set_pool_status(self.admin, pool.pk, PoolStatus.ACTIVE)

    def test_the_brief_says_whether_the_request_is_pooled(self):
        services.approve(actor=self.buyer, task_id=self.task.pk)
        brief = Brief.objects.get(task=self.task)
        self.assertIs(brief.content["routing"]["pool_eligible"], True)

    def test_the_task_page_offers_the_matching_pools(self):
        services.approve(actor=self.buyer, task_id=self.task.pk)
        services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        task = self.approved(office=self.rival_office)
        self.client.force_login(self.buyer)
        html = self.client.get(f"/en/back-office/queue/{task.pk}/").content.decode()
        self.assertIn('name="pool"', html)
        self.assertIn("PL-", html)
        self.assertIn("6001772100000", html)

    def test_pools_in_the_admin(self):
        services.approve(actor=self.buyer, task_id=self.task.pk)
        services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        url = "/en/admin/campaigns/campaignpool/"
        for user in (self.buyer, self.lead, self.admin):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertContains(self.client.get(url), "6001772100000")
        for user in (self.content, self.finance, self.owner):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertNotEqual(self.client.get(url).status_code, 200)


META_CLIENT = {"meta": "campaigns.integrations.meta.MetaClient"}


@override_settings(AD_PLATFORM_CLIENTS=META_CLIENT, META_EGP_PER_USD=None)
class BuildOnMetaTests(ReviewSetup):
    """US-META-02: the media buyer builds the approved request on Meta from its task page (FR-6.10, ROADMAP Q30)."""

    def setUp(self):
        from ad_channels.test_utils import TEST_KEYS, FakeMetaLauncher, make_connected_bm

        super().setUp()
        self.enterContext(TEST_KEYS)
        self.meta = FakeMetaLauncher()
        self.enterContext(mock.patch("ad_channels.meta_ads.sync.client_for", self.meta))
        self.meta_account = make_ad_account(external_id="act_1001", business_manager=make_connected_bm(),
                                            currency="USD")
        services.approve(actor=self.buyer, task_id=self.task.pk)
        self.refresh()

    def build(self, actor=None, **options):
        options.setdefault("ad_account", self.meta_account)
        options.setdefault("page_id", "p1")
        options.setdefault("lead_form_id", "f1")
        return services.build_on_network(actor=actor or self.buyer, task_id=self.task.pk, **options)

    def stored_launch(self):
        from ad_channels.models import MetaLaunch

        return MetaLaunch.objects.get(campaign=self.campaign)

    def test_build_on_meta_records_the_platform_campaign(self):
        self.build()
        launch = self.stored_launch()
        self.refresh()
        record = PlatformCampaign.objects.get(request=self.campaign)
        self.assertEqual((record.external_id, record.network_campaign_id, record.ad_account),
                         (launch.meta_adset_id, launch.meta_campaign_id, self.meta_account))
        self.assertEqual(record.budget_cap_usd, self.campaign.platform_budget_usd)
        self.assertEqual(self.campaign.status, Status.LIVE)
        self.assertEqual((self.task.deployed_by, record.created_by, launch.launched_by), (self.buyer,) * 3)

    def test_dark_page_build_opens_a_pool(self):
        """FR-7.1: a poolable request built on Meta opens a pool on the new ad set."""
        self.assertTrue(self.campaign.poolable)
        self.build()
        record = PlatformCampaign.objects.get(request=self.campaign)
        self.assertIsNotNone(record.pool)
        self.assertEqual(record.pool.external_id, self.stored_launch().meta_adset_id)

    def test_a_lead_for_the_built_adset_reaches_the_office(self):
        from leads.models import Lead
        from leads.tests import WEBHOOKS, sample_lead, sample_webhook, signed

        self.build()
        adset = self.stored_launch().meta_adset_id
        body = json.dumps(sample_webhook("900183_441")).encode()
        with override_settings(**WEBHOOKS), mock.patch(
            "campaigns.integrations.meta.MetaClient.fetch_lead", return_value=sample_lead("900183_441", adset)
        ), self.captureOnCommitCallbacks(execute=True):
            response = self.client.post("/api/v1/webhooks/meta/leadgen", body, content_type="application/json",
                                        HTTP_X_HUB_SIGNATURE_256=signed(body))
        self.assertEqual(response.json(), {"received": 1})
        self.assertEqual(Lead.objects.get().office, self.office)

    def test_failed_recording_pauses_on_meta(self):
        with mock.patch("campaigns.services.record_platform_campaign", side_effect=ValidationError("taken")):
            with self.assertRaises(ValidationError):
                self.build()
        launch = self.stored_launch()
        self.assertEqual(self.meta.called("set_status")[-1], {"object_id": launch.meta_campaign_id, "status": "PAUSED"})
        self.refresh()
        self.assertTrue(self.task.awaiting_deployment)
        self.assertFalse(PlatformCampaign.objects.filter(request=self.campaign).exists())

    def test_failed_recording_can_be_built_again_or_discarded(self):
        """Final review: a build paused because recording failed must not lock the task."""
        from ad_channels.models import MetaLaunch

        with mock.patch("campaigns.services.record_platform_campaign", side_effect=ValidationError("taken")):
            with self.assertRaises(ValidationError):
                self.build()
        launch = self.stored_launch()
        self.assertEqual(launch.status, MetaLaunch.Status.BUILD_FAILED)
        self.assertIn("taken", launch.last_error)
        self.build()
        self.refresh()
        self.assertEqual(self.campaign.status, Status.LIVE)
        self.assertEqual(len(self.meta.called("create_campaign")), 1)
        self.assertEqual(self.meta.called("set_status")[-1],
                         {"object_id": self.stored_launch().meta_campaign_id, "status": "ACTIVE"})

    def test_approving_on_the_page_offers_the_build(self):
        """Final review: the form appears after approving from the same page, without a reload."""
        from .views import ReviewTaskView

        task = ReviewTask.objects.get(campaign=self.sent_campaign())
        page = live(ReviewTaskView, self.buyer, f"/en/back-office/queue/{task.pk}/", pk=task.pk)
        page.send_event("approve")
        context = page.view_instance.get_context_data()
        self.assertTrue(context["can_build"])
        self.assertEqual(page.get_state()["budget_usd"], "25.86")
        self.assertIn('dj-submit="build_on_meta"', page.render())

    def test_a_meta_refusal_is_a_validation_error_and_resumes(self):
        from ad_channels.meta_ads.client import MetaError

        self.meta.fail_on["create_ad"] = MetaError("Temporary problem (Meta error 2)")
        with self.assertRaisesMessage(ValidationError, "Temporary problem"):
            self.build()
        self.refresh()
        self.assertTrue(self.task.awaiting_deployment)
        self.build()
        self.assertEqual(len(self.meta.called("create_campaign")), 1)

    def test_create_campaign_refused_once_a_build_exists(self):
        from ad_channels.meta_ads.client import MetaError

        self.meta.fail_on["create_ad"] = MetaError("boom")
        with self.assertRaises(ValidationError):
            self.build()
        with self.assertRaises(ValidationError) as caught:
            services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        self.assertEqual(caught.exception.code, "meta")
        services.discard_network_build(actor=self.buyer, task_id=self.task.pk)
        services.create_campaign(actor=self.buyer, task_id=self.task.pk, **self.IDS)
        self.refresh()
        self.assertEqual(self.campaign.status, Status.LIVE)

    def test_only_the_decider_may_build(self):
        for user in (self.buyer2, self.owner, self.content, self.finance):
            with self.subTest(user=user.username), self.assertRaises(PermissionDenied):
                self.build(actor=user)
            with self.subTest(user=user.username), self.assertRaises(PermissionDenied):
                services.discard_network_build(actor=user, task_id=self.task.pk)
        self.assertEqual(self.meta.calls, [])

    def test_an_unapproved_task_is_refused(self):
        task = ReviewTask.objects.get(campaign=self.sent_campaign())
        with self.assertRaises(ValidationError):
            services.build_on_network(actor=self.lead, task_id=task.pk, ad_account=self.meta_account,
                                      page_id="p1", lead_form_id="f1")

    def page(self, user=None):
        from .views import ReviewTaskView

        url = f"/en/back-office/queue/{self.task.pk}/"
        return live(ReviewTaskView, user or self.buyer, url, pk=self.task.pk)

    def test_the_page_builds_on_meta(self):
        page = self.page()
        self.assertTrue(page.view_instance.get_context_data()["can_build"])
        page.send_event("choose_meta_account", value=str(self.meta_account.pk))
        page.send_event("choose_meta_page", value="p1")
        page.send_event("choose_meta_form", value="f1")
        page.send_event("build_on_meta")
        page.render_async()
        self.refresh()
        self.assertEqual(self.campaign.status, Status.LIVE)
        self.assertEqual((page.get_state()["error"], page.get_state()["meta_error"]), ("", ""))

    def test_the_page_shows_a_failed_build_and_discards_it(self):
        from ad_channels.meta_ads.client import MetaError

        self.meta.fail_on["create_ad"] = MetaError("Meta is down")
        page = self.page()
        page.send_event("choose_meta_account", value=str(self.meta_account.pk))
        page.send_event("choose_meta_page", value="p1")
        page.send_event("choose_meta_form", value="f1")
        page.send_event("build_on_meta")
        page.render_async()
        self.assertIn("Meta is down", page.get_state()["meta_error"])
        page.send_event("discard_meta_build")
        from ad_channels.models import MetaLaunch

        self.assertEqual(len(self.meta.called("delete_object")), 1)
        self.assertFalse(MetaLaunch.objects.exists())

    def test_choosing_shows_that_meta_is_being_asked(self):
        """Pages and forms take seconds to come from Meta: say so while they load (djust dj-loading)."""
        html = self.page().render()
        for event, text in (("choose_meta_account", "Loading Facebook pages…"),
                            ("choose_meta_page", "Loading lead forms…")):
            with self.subTest(event=event):
                start = html.index(f'dj-loading.for="{event}"')
                self.assertIn(text, html[start:start + 600])
        self.assertIn('dj-change="choose_meta_account" dj-loading.disable', html)
        # Not on the page list: djust restores the state it saw on load (disabled
        # until an account is chosen), which left it stuck disabled (checked in a browser).
        self.assertNotIn('dj-change="choose_meta_page" dj-loading.disable', html)

    def test_a_refused_build_says_why_next_to_the_button(self):
        """2026-12-15: a budget under Meta's minimum showed only at the top of the page, out of sight."""
        page = self.page()
        page.send_event("choose_meta_account", value=str(self.meta_account.pk))
        page.send_event("choose_meta_page", value="p1")
        page.send_event("choose_meta_form", value="f1")
        state = page.get_state()
        form = {"budget_usd": "0.50", "starts_on": state["starts_on"], "ends_on": state["ends_on"],
                "interests": state["interests"], **{f"creative_{pk}": "on" for pk in state["creative_ids"]}}
        page.send_event("build_on_meta", **form)
        page.render_async()
        html = page.render()
        section = html[html.index('aria-labelledby="meta-build-heading"'):html.index("</section>",
                       html.index('aria-labelledby="meta-build-heading"'))]
        self.assertIn("at least 1 USD", section)
        self.assertEqual(html.count("at least 1 USD"), 1)
        self.assertEqual(self.meta.called("create_campaign"), [])

    def chosen_page(self):
        page = self.page()
        page.send_event("choose_meta_account", value=str(self.meta_account.pk))
        page.send_event("choose_meta_page", value="p1")
        page.send_event("choose_meta_form", value="f1")
        return page

    def submitted(self, page, **fields):
        state = page.get_state()
        form = {"budget_usd": state["budget_usd"], "starts_on": state["starts_on"], "ends_on": state["ends_on"],
                "interests": state["interests"], "meta_title": state["meta_title"],
                **{f"creative_{pk}": "on" for pk in state["creative_ids"]}, **fields}
        page.send_event("build_on_meta", **form)
        page.render_async()

    def test_form_starts_with_what_the_campaign_advertises(self):
        """2026-12-16: the buyer names the campaign on Meta; the form offers the target."""
        self.assertEqual(self.page().get_state()["meta_title"], str(self.campaign.target_label))

    def test_build_sends_the_typed_title(self):
        page = self.chosen_page()
        self.submitted(page, meta_title="Spring push")
        launch = self.stored_launch()
        self.assertEqual(launch.title, "Spring push")
        self.assertEqual(self.meta.called("create_campaign")[0]["name"], launch.meta_name)

    def test_failed_build_shows_its_name_locked(self):
        from ad_channels.meta_ads.client import MetaError

        self.meta.fail_on["create_adset"] = MetaError("Meta is down")
        self.submitted(self.chosen_page(), meta_title="Spring push")
        page = self.page()
        context = page.view_instance.get_context_data()
        self.assertTrue(context["meta_title_locked"])
        html = page.render()
        field = html[html.index('name="meta_title"') - 200:html.index('name="meta_title"') + 600]
        self.assertIn("disabled", field)
        self.assertIn("Discard the build to rename it.", field)
        self.assertIn(self.stored_launch().meta_name, field)

    def test_a_tab_opened_before_another_build_resumes_under_that_name(self):
        """Review 2026-12-16: the locked field showed the old default and every submit was refused."""
        from ad_channels.meta_ads.client import MetaError

        page = self.chosen_page()  # Opened first: the default name.
        self.meta.fail_on["create_adset"] = MetaError("Meta is down")
        self.submitted(self.chosen_page(), meta_title="Spring push")  # Another tab builds and fails.
        self.assertIn(">", page.render())
        self.assertEqual(page.view_instance.get_context_data()["meta_title"], "Spring push")
        state = page.get_state()
        form = {"budget_usd": state["budget_usd"], "starts_on": state["starts_on"], "ends_on": state["ends_on"],
                "interests": state["interests"], **{f"creative_{pk}": "on" for pk in state["creative_ids"]}}
        page.send_event("build_on_meta", **form)  # The locked field isn't sent.
        page.render_async()
        self.assertEqual(page.get_state()["meta_error"], "")
        self.assertEqual(self.stored_launch().title, "Spring push")
        self.assertEqual(self.stored_launch().status, "active")

    def test_handlers_refuse_a_role_without_the_capability(self):
        from .views import ReviewTaskView

        page = live(ReviewTaskView, self.content, f"/en/back-office/queue/{self.task.pk}/", pk=self.task.pk)
        for event in ("choose_meta_account", "build_on_meta", "discard_meta_build"):
            with self.subTest(event=event):
                self.assertEqual(page.send_event(event, value="1")["error"], "Permission denied")
        self.assertEqual(self.meta.calls, [])

    def test_the_page_shows_the_form_without_the_token(self):
        from ad_channels.test_utils import TOKEN

        self.client.force_login(self.buyer)
        html = self.client.get(f"/en/back-office/queue/{self.task.pk}/").content.decode()
        self.assertIn('dj-submit="build_on_meta"', html)
        self.assertIn("act_1001", html)
        self.assertNotIn(TOKEN, html)
        arabic = self.client.get(f"/ar/back-office/queue/{self.task.pk}/")
        self.assertEqual(arabic.status_code, 200)

    def test_build_form_hidden_with_the_manual_client(self):
        with override_settings(AD_PLATFORM_CLIENTS={}):
            self.assertFalse(self.page().view_instance.get_context_data()["can_build"])
