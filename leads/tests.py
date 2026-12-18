"""Leads: intake, routing, the pipeline and organic batches (SRS §3.3, §4.3, §6.1; ROADMAP M5, M7)."""

import datetime
import hashlib
import hmac
import io
import json
from collections import Counter
from decimal import Decimal
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone, translation
from djust.testing import LiveViewTestClient

from accounts.roles import Role
from accounts.test_utils import make_office, make_user
from adops.test_utils import make_ad_account
from campaigns import services as campaign_services
from campaigns.integrations.base import IntegrationError
from campaigns.integrations.fake import FakeClient, sample_lead, sample_webhook
from campaigns.models import BudgetKind, Campaign, Destination, Status, TargetKind
from catalog.models import AudiencePreset
from creatives.test_utils import TemporaryUploadsMixin, make_creative, make_project

from . import parsers, routing, selectors, services
from .models import EventKind, Immutable, InboundLead, InboundStatus, Lead, LeadEvent, RoutingDrawLog, Source, Stage
from .views import LeadDetailView, LeadListView

SECRET = "test-app-secret"
FAKE_META = {"meta": "campaigns.integrations.fake.FakeClient"}
WEBHOOKS = {"META_APP_SECRET": SECRET, "META_WEBHOOK_VERIFY_TOKEN": "verify-me", "GOOGLE_LEAD_FORM_KEY": "g-key"}


def signed(body):
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


class LeadSetup(TemporaryUploadsMixin, TestCase):
    """Two offices in one pool on ad set 6001_7721 ($35 and $25 a day), and a buyer."""

    ADSET = "6001_7721"

    def setUp(self):
        self.enterContext(translation.override("en"))
        FakeClient.leads = {}
        self.cairo = make_office("Cairo Homes")
        self.nour = make_office("Nour Realty")
        self.owner = make_user("owner", Role.BROKER_OWNER, office=self.cairo, email="owner@cairo.test")
        self.member = make_user("sara", Role.BROKER_TEAM_MEMBER, office=self.cairo, email="sara@cairo.test")
        self.colleague = make_user("omar", Role.BROKER_TEAM_MEMBER, office=self.cairo, email="omar@cairo.test")
        self.rival = make_user("rival", Role.BROKER_OWNER, office=self.nour, email="r@nour.test")
        self.buyer = make_user("buyer", Role.MEDIA_BUYER, email="buyer@lh.test")
        self.lead_buyer = make_user("lead", Role.MEDIA_BUYER, Role.MEDIA_BUYING_LEAD, email="lead@lh.test")
        self.content = make_user("content", Role.CONTENT_MANAGER, email="content@lh.test")
        self.project = make_project("O West", area="6th of October", developer="Orascom")
        self.creative = make_creative("O West launch", project=self.project)
        self.audience = AudiencePreset.objects.create(name_en="October buyers", area=self.project.area)
        self.cairo_record = self.live_campaign(self.cairo, "35", adset=self.ADSET)
        self.pool = self.cairo_record.pool
        self.nour_record = self.live_campaign(self.nour, "25", pool=self.pool)

    def live_campaign(self, office, budget, *, adset="", pool=None, **fields):
        fields.setdefault("destination", Destination.DARK_PAGE)
        fields.setdefault("budget_kind", BudgetKind.DAILY)
        campaign = Campaign.objects.create(
            office=office, target_kind=TargetKind.PROJECT, project=self.project,
            developer=self.project.developer, area=self.project.area, audience=self.audience,
            budget_usd=Decimal(budget), starts_on=timezone.localdate(), status=Status.AI_BUILDING, **fields,
        )
        campaign.creatives.add(self.creative)
        accounts = self.__dict__.setdefault("_ad_accounts", {})
        if campaign.channel not in accounts:
            accounts[campaign.channel] = make_ad_account(campaign.channel)
        return campaign_services.record_platform_campaign(
            campaign.pk, created_by=self.buyer, ad_account_id=accounts[campaign.channel].pk, external_id=adset,
            pool_id=pool.pk if pool else None,
        )

    def deliver(self, leadgen_id="900183_441", adset=None, **person):
        """A Meta lead stored as the webhook would store it, with its details, then routed."""
        [inbound_id] = services.record_meta_webhook(sample_webhook(leadgen_id))
        InboundLead.objects.filter(pk=inbound_id).update(details=sample_lead(leadgen_id, adset or self.ADSET, **person))
        return services.process(inbound_id)


class DrawTests(TestCase):
    """FR-7.8, FR-7.9, FR-11.11."""

    CANDIDATES = [
        routing.Candidate(office_id=1, request_id=11, daily_budget_usd=Decimal("35")),
        routing.Candidate(office_id=2, request_id=12, daily_budget_usd=Decimal("30")),
        routing.Candidate(office_id=3, request_id=13, daily_budget_usd=Decimal("25")),
    ]

    def test_weights_are_budget_shares(self):
        """The §4.3 example: $35, $30, $25 of $90."""
        weights = routing.weights_for(self.CANDIDATES)
        self.assertEqual([w["weight"] for w in weights], ["0.3889", "0.3333", "0.2778"])
        self.assertEqual([w["cents"] for w in weights], [3500, 3000, 2500])

    def test_a_draw_replays_from_its_seed_and_weights(self):
        result = routing.draw(self.CANDIDATES)
        self.assertEqual(len(result.seed), 64)
        self.assertEqual(routing.replay(result.seed, result.weights), result.winner)
        again = routing.draw(self.CANDIDATES, seed=result.seed)
        self.assertEqual(again.winner, result.winner)

    def test_each_office_wins_its_budget_share(self):
        wins = Counter(routing.draw(self.CANDIDATES, seed=f"seed-{i}").winner["office"] for i in range(6000))
        for office, share in (("1", 35 / 90), ("2", 30 / 90), ("3", 25 / 90)):
            with self.subTest(office=office):
                self.assertAlmostEqual(wins[office] / 6000, share, delta=0.025)

    def test_without_budgets_every_candidate_counts_the_same(self):
        rows = routing.weights_for([routing.Candidate(1, 11, None), routing.Candidate(2, 12, Decimal("0"))])
        self.assertEqual([r["cents"] for r in rows], [1, 1])

    def test_a_total_budget_counts_per_scheduled_day(self):
        """ROADMAP Q21b: $300 over 10 days weighs as $30 a day."""
        from campaigns.pricing import daily_budget

        start = datetime.date(2026, 12, 1)
        self.assertEqual(daily_budget("lifetime", Decimal("300"), start, start + datetime.timedelta(days=9)), Decimal("30.00"))
        self.assertEqual(daily_budget("daily", Decimal("35"), start, None), Decimal("35"))
        self.assertIsNone(daily_budget("lifetime", Decimal("300"), start, None))


class RoutingTests(LeadSetup):
    def test_a_pooled_lead_goes_to_one_member_with_a_logged_draw(self):
        lead = self.deliver(full_name="Hana Adel", phone="+201001234567")
        self.assertIn(lead.office, (self.cairo, self.nour))
        self.assertEqual((lead.full_name, lead.phone_number, lead.routing_id), ("Hana Adel", "+201001234567", self.ADSET))
        self.assertEqual(lead.answers, {"preferred_unit_type": "Townhouse"})
        self.assertEqual(lead.stage, Stage.NEW)
        self.assertEqual(lead.source, Source.META)
        self.assertRegex(lead.code, r"^LD-\d{5}$")
        draw = lead.draw
        self.assertEqual(draw.pool, self.pool)
        self.assertEqual(draw.drawn_office, lead.office)
        self.assertEqual([w["office"] for w in draw.weights], [str(self.cairo.pk), str(self.nour.pk)])
        self.assertEqual(Decimal(draw.drawn_weight), Decimal("0.5833") if lead.office == self.cairo else Decimal("0.4167"))
        self.assertEqual(routing.replay(draw.seed, draw.weights)["office"], str(lead.office_id))
        self.assertEqual(list(lead.events.values_list("kind", flat=True)), [EventKind.CREATED])
        self.assertEqual(InboundLead.objects.get().status, InboundStatus.DELIVERED)

    def test_the_same_person_twice_is_two_leads_and_two_draws(self):
        """FR-7.11: no duplicate suppression."""
        self.deliver("lead-1", full_name="Hana", phone="+201001234567")
        self.deliver("lead-2", full_name="Hana", phone="+201001234567")
        self.assertEqual(Lead.objects.filter(phone_number="+201001234567").count(), 2)
        self.assertEqual(RoutingDrawLog.objects.count(), 2)

    def test_a_repeated_webhook_creates_nothing(self):
        self.deliver("lead-1")
        self.assertEqual(services.record_meta_webhook(sample_webhook("lead-1")), [])
        self.assertEqual(services.process(InboundLead.objects.get().pk), None)  # delivered already
        self.assertEqual(Lead.objects.count(), 1)

    def test_a_paused_member_still_gets_leads_only_when_no_one_is_live(self):
        Campaign.objects.filter(pk=self.nour_record.request_id).update(status=Status.PAUSED_LOW_BALANCE)
        for number in range(5):
            self.assertEqual(self.deliver(f"lead-{number}").office, self.cairo)
        Campaign.objects.filter(pk=self.cairo_record.request_id).update(status=Status.ENDED)
        self.assertIn(self.deliver("lead-last").office, (self.cairo, self.nour))

    def test_score_and_tier_never_change_the_odds(self):
        """FR-11.11: the same seed gives the same office whatever the tier."""
        lead = self.deliver()
        seed, weights = lead.draw.seed, lead.draw.weights
        type(self.cairo).objects.filter(pk=self.cairo.pk).update(spend_tier="platinum")
        self.assertEqual(routing.replay(seed, weights)["office"], str(lead.office_id))
        from campaigns import selectors as campaign_selectors

        _pool, records = campaign_selectors.routing_candidates("meta", self.ADSET)
        rebuilt = routing.weights_for(
            [routing.Candidate(r.request.office_id, r.request_id, r.request.daily_budget_usd) for r in records]
        )
        self.assertEqual(rebuilt, weights)

    def test_an_unmapped_lead_waits_and_is_delivered_once_its_campaign_exists(self):
        """FR-7.6: never dropped; released when a media buyer records the campaign."""
        self.assertIsNone(self.deliver("lead-x", adset="6009_8841"))
        inbound = InboundLead.objects.get()
        self.assertEqual((inbound.status, inbound.routing_id), (InboundStatus.UNMAPPED, "6009_8841"))
        self.assertFalse(Lead.objects.exists())
        # The record is in the database: a restart loses nothing. Recording
        # the campaign queues route_waiting after commit (tests run it at once).
        with self.captureOnCommitCallbacks(execute=True):
            record = self.live_campaign(self.nour, "20", adset="6009_8841",
                                        destination=Destination.LANDING_PAGE)
        lead = Lead.objects.get()
        self.assertEqual((lead.office, lead.request_id), (self.nour, record.request_id))
        inbound.refresh_from_db()
        self.assertEqual(inbound.status, InboundStatus.DELIVERED)

    @override_settings(AD_PLATFORM_CLIENTS=FAKE_META)
    def test_details_are_fetched_from_the_network_and_a_failure_is_retried(self):
        [inbound_id] = services.record_meta_webhook(sample_webhook("lead-9"))
        with self.assertRaises(IntegrationError):
            services.process(inbound_id)
        inbound = InboundLead.objects.get()
        self.assertEqual((inbound.status, inbound.attempts), (InboundStatus.FAILED, 1))
        FakeClient.leads["lead-9"] = sample_lead("lead-9", self.ADSET)
        lead = services.process(inbound_id)
        self.assertEqual(lead.external_id, "lead-9")
        self.assertEqual(InboundLead.objects.get().status, InboundStatus.DELIVERED)

    def test_the_manual_client_cant_fetch_yet(self):
        [inbound_id] = services.record_meta_webhook(sample_webhook("lead-9"))
        with self.assertRaises(IntegrationError):
            services.process(inbound_id)

    def test_delivery_time_is_kept(self):
        """FR-7.12: from the first ping to delivery."""
        lead = self.deliver()
        self.assertIsNotNone(lead.received_at)
        self.assertLess(lead.delivery_seconds, 60)

    def test_new_leads_are_pushed_to_the_office_pages_after_commit(self):
        with mock.patch("djust.push_to_view") as push:
            with self.captureOnCommitCallbacks(execute=True):
                lead = self.deliver()
        push.assert_called_once_with(
            "leads.views.LeadListView", handler="handle_lead_arrived", payload={"lead_id": lead.pk},
            scope=f"office-{lead.office_id}", tenant=str(lead.office_id),
        )

    def test_history_and_draws_never_change(self):
        lead = self.deliver()
        event = lead.events.get()
        event.note = "changed"
        with self.assertRaises(Immutable):
            event.save()
        with self.assertRaises(Immutable):
            lead.draw.delete()

    def test_replay_command_routes_sample_leads(self):
        out = io.StringIO()
        call_command("replay_sample_leads", adset=self.ADSET, count=3, stdout=out)
        self.assertEqual(Lead.objects.count(), 3)
        self.assertIn("3 delivered", out.getvalue())


@override_settings(**WEBHOOKS, AD_PLATFORM_CLIENTS=FAKE_META)
class WebhookTests(LeadSetup):
    URL = "/api/v1/webhooks/meta/leadgen"

    def post(self, payload, signature=None):
        body = json.dumps(payload).encode()
        return self.client.post(self.URL, body, content_type="application/json",
                                HTTP_X_HUB_SIGNATURE_256=signature if signature is not None else signed(body))

    def test_meta_subscription_check(self):
        ok = self.client.get(self.URL, {"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
        self.assertEqual((ok.status_code, ok.content), (200, b"42"))
        bad = self.client.get(self.URL, {"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"})
        self.assertEqual(bad.status_code, 403)

    def test_a_signed_webhook_is_stored_and_delivered(self):
        """§6.1 sample, end to end (tests run queued tasks at once)."""
        FakeClient.leads["900183_441"] = sample_lead("900183_441", self.ADSET)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post(sample_webhook("900183_441"))
        self.assertEqual(response.json(), {"received": 1})
        self.assertEqual(Lead.objects.get().external_id, "900183_441")
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.post(sample_webhook("900183_441")).json(), {"received": 0})
        self.assertEqual(Lead.objects.count(), 1)

    def test_meta_gets_200_even_when_reading_the_lead_fails(self):
        """With DEBUG the job runs inside the request: its failure must not become a 500 for Meta (2026-12-18)."""
        # assertLogs outside: the callbacks run when captureOnCommitCallbacks closes.
        with self.assertLogs("django.test", "ERROR"), self.captureOnCommitCallbacks(execute=True):
            response = self.post(sample_webhook("lead-unreadable"))
        self.assertEqual((response.status_code, response.json()), (200, {"received": 1}))
        inbound = InboundLead.objects.get()
        self.assertEqual(inbound.status, InboundStatus.FAILED)
        self.assertTrue(inbound.error)

    def test_a_bad_signature_is_refused(self):
        self.assertEqual(self.post(sample_webhook("x"), signature="sha256=00").status_code, 403)
        self.assertEqual(self.post(sample_webhook("x"), signature="").status_code, 403)
        self.assertFalse(InboundLead.objects.exists())

    @override_settings(META_APP_SECRET="", GOOGLE_LEAD_FORM_KEY="")
    def test_without_secrets_everything_is_refused(self):
        self.assertEqual(self.post(sample_webhook("x")).status_code, 403)
        google = self.client.post("/api/v1/webhooks/google/leadform", json.dumps({"lead_id": "1", "google_key": ""}),
                                  content_type="application/json")
        self.assertEqual(google.status_code, 403)

    def test_google_lead_forms_route_by_campaign_id(self):
        record = self.live_campaign(self.nour, "40", adset="21000000001", channel="google",
                                    destination=Destination.LANDING_PAGE)
        payload = {
            "lead_id": "Lead-123", "campaign_id": 21000000001, "google_key": "g-key", "is_test": False,
            "user_column_data": [
                {"column_id": "FULL_NAME", "string_value": "Omar Nabil"},
                {"column_id": "PHONE_NUMBER", "string_value": "+201112223334"},
                {"column_name": "Budget", "string_value": "5M"},
            ],
        }
        url = "/api/v1/webhooks/google/leadform"
        self.assertEqual(self.client.post(url, json.dumps({**payload, "google_key": "wrong"}),
                                          content_type="application/json").status_code, 403)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, json.dumps(payload), content_type="application/json")
        lead = Lead.objects.get()
        self.assertEqual((lead.office, lead.request_id, lead.source), (self.nour, record.request_id, Source.GOOGLE))
        self.assertEqual((lead.full_name, lead.phone_number, lead.answers), ("Omar Nabil", "+201112223334", {"budget": "5M"}))
        self.assertNotIn("google_key", InboundLead.objects.get().payload)

    def test_google_test_data_waits_in_staging(self):
        """Decided 2026-12-13 (ROADMAP M7): "Send test data" never reaches a broker."""
        self.live_campaign(self.nour, "40", adset="21000000001", channel="google",
                           destination=Destination.LANDING_PAGE)
        payload = {
            "lead_id": "TeSter-123", "campaign_id": 21000000001, "google_key": "g-key", "is_test": True,
            "user_column_data": [{"column_id": "FULL_NAME", "string_value": "Test Person"}],
        }
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post("/api/v1/webhooks/google/leadform", json.dumps(payload),
                                        content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Lead.objects.exists())
        inbound = InboundLead.objects.get()
        self.assertEqual((inbound.status, inbound.routing_id, inbound.is_test),
                         (InboundStatus.TEST, "21000000001", True))
        # Not counted as waiting, and staff can't push it through.
        self.assertEqual(selectors.waiting_count(), 0)
        self.assertEqual(services.route_again(self.lead_buyer, [inbound.pk]), 0)
        services.route_waiting("google", "21000000001")
        self.assertFalse(Lead.objects.exists())


class MetaPageLeadsTests(TestCase):
    """The latest Meta lead of each Page, for the Business Manager's "Next steps" (§4.3)."""

    def lead(self, page_id, status, error="", minutes_ago=0, source=Source.META):
        return InboundLead.objects.create(
            source=source, external_id=f"{page_id}-{status}-{minutes_ago}-{source}", payload={"page_id": page_id},
            status=status, error=error, received_at=timezone.now() - datetime.timedelta(minutes=minutes_ago),
        )

    def test_the_latest_lead_of_each_page_decides(self):
        from campaigns.integrations.meta import LEADS_ACCESS_HINT

        from . import selectors

        self.lead("p1", InboundStatus.DELIVERED, minutes_ago=30)
        self.lead("p1", InboundStatus.FAILED, error=f"(Meta error 100, subcode 33) {LEADS_ACCESS_HINT}")
        self.lead("p2", InboundStatus.FAILED, error="Couldn't reach Meta", minutes_ago=5)
        self.lead("p2", InboundStatus.UNMAPPED, minutes_ago=1)
        self.lead("p3", InboundStatus.FAILED, error="Couldn't reach Meta")
        self.lead("p4", InboundStatus.RECEIVED)
        self.lead("p5", InboundStatus.DELIVERED, source=Source.GOOGLE)
        found = selectors.meta_page_leads(["p1", "p2", "p3", "p4", "p5", "p6"])
        self.assertEqual(
            {page: leads.state for page, leads in found.items()},
            {"p1": "blocked", "p2": "arriving", "p3": "failing", "p4": "pending"},
        )

    def test_no_pages_no_query(self):
        from . import selectors

        with self.assertNumQueries(0):
            self.assertEqual(selectors.meta_page_leads([]), {})


class ParserTests(TestCase):
    def test_meta_first_and_last_names_and_limits(self):
        details = parsers.meta_details({
            "adset_id": "1", "created_time": "2026-11-03T10:42:00+0000",
            "field_data": [{"name": "first_name", "values": ["Hana"]}, {"name": "last_name", "values": ["Adel"]},
                           {"name": "email", "values": ["h@x.test"]}, "junk"],
        })
        self.assertEqual((details.full_name, details.email), ("Hana Adel", "h@x.test"))
        self.assertEqual(details.signed_up_at.year, 2026)

    def test_only_leadgen_changes_are_read(self):
        payload = sample_webhook("a", "b")
        payload["entry"][0]["changes"].append({"field": "feed", "value": {"leadgen_id": "c"}})
        self.assertEqual([c["leadgen_id"] for c in parsers.meta_leadgen_changes(payload)], ["a", "b"])
        self.assertEqual(parsers.meta_leadgen_changes({"object": "user"}), [])


class _PageRequests(RequestFactory):
    def __init__(self, path, **defaults):
        super().__init__(**defaults)
        self.page_path = path

    def get(self, path, *args, **kwargs):
        return super().get(self.page_path, *args, **kwargs)


def live(view_class, user, path, **params):
    """A mounted lead page with the office bound, as djust's live mount binds it."""

    class WithOffice(view_class):
        def mount(self, request, **kwargs):
            self._ensure_tenant(request)
            return super().mount(request, **kwargs)

    return LiveViewTestClient(WithOffice, user=user, request_factory=_PageRequests(path)).mount(**params)


class PipelineTests(LeadSetup):
    """§3.3 and ROADMAP Q14: the owner sees and assigns every lead; a member sees their own."""

    def setUp(self):
        super().setUp()
        # Draws are random: deliver until both offices have leads.
        for number in range(80):
            self.deliver(f"c-{number}")
            if number >= 5 and Lead.objects.values("office").distinct().count() == 2:
                break
        self.mine = Lead.objects.filter(office=self.cairo).first()
        self.theirs = Lead.objects.filter(office=self.nour).first()
        self.assertIsNotNone(self.mine)
        self.assertIsNotNone(self.theirs)

    def test_owner_sees_the_office_and_a_member_only_their_own(self):
        self.assertEqual(set(services.visible_leads(self.owner)), set(Lead.objects.filter(office=self.cairo)))
        self.assertEqual(list(services.visible_leads(self.member)), [])
        services.assign(self.owner, self.mine.pk, self.member.pk)
        self.assertEqual(list(services.visible_leads(self.member)), [self.mine])
        self.assertEqual(list(services.visible_leads(self.colleague)), [])
        with self.assertRaises(PermissionDenied):
            services.visible_leads(self.buyer)

    def test_other_offices_and_colleagues_leads_are_refused_everywhere(self):
        services.assign(self.owner, self.mine.pk, self.member.pk)
        for actor, lead_id in ((self.owner, self.theirs.pk), (self.colleague, self.mine.pk)):
            with self.subTest(actor=actor.username):
                with self.assertRaises(PermissionDenied):
                    services.change_stage(actor, lead_id, Stage.CONTACTED)
                with self.assertRaises(PermissionDenied):
                    services.add_note(actor, lead_id, "hello")
                self.client.force_login(actor)
                self.assertEqual(self.client.get(f"/en/portal/leads/{lead_id}/").status_code, 404)
        with self.assertRaises(PermissionDenied):
            services.assign(self.member, self.mine.pk, self.member.pk)  # no assign_leads
        with self.assertRaises(ValidationError):
            services.assign(self.owner, self.mine.pk, self.rival.pk)  # another office's person

    def test_every_change_lands_in_the_history(self):
        services.assign(self.owner, self.mine.pk, self.member.pk)
        services.change_stage(self.member, self.mine.pk, Stage.CONTACTED)
        services.add_note(self.member, self.mine.pk, "Called, will visit Friday.")
        services.change_stage(self.member, self.mine.pk, Stage.CONTACTED)  # no change, no entry
        with self.assertRaises(ValidationError):
            services.change_stage(self.member, self.mine.pk, "won")
        with self.assertRaises(ValidationError):
            services.add_note(self.member, self.mine.pk, "   ")
        events = list(LeadEvent.objects.filter(lead=self.mine).order_by("pk"))
        self.assertEqual([e.kind for e in events], [EventKind.CREATED, EventKind.ASSIGNED, EventKind.STAGE, EventKind.NOTE])
        self.assertEqual((events[2].actor, events[2].from_stage, events[2].to_stage), (self.member, Stage.NEW, Stage.CONTACTED))
        self.assertEqual(events[3].note, "Called, will visit Friday.")

    def test_list_page_filters_and_counts(self):
        client = live(LeadListView, self.owner, "/en/portal/leads/")
        count = Lead.objects.filter(office=self.cairo).count()
        self.assertEqual(client.view_instance._page.paginator.count, count)
        services.change_stage(self.owner, self.mine.pk, Stage.SERIOUS)
        client.send_event("set_filter", field="stage", value="serious")
        self.assertEqual(list(client.view_instance._page.object_list), [self.mine])
        client.send_event("clear_filters")
        client.send_event("search", value=self.mine.code)
        self.assertEqual(list(client.view_instance._page.object_list), [self.mine])
        client.view_instance.handle_lead_arrived(lead_id=self.mine.pk)
        self.assertEqual(client.view_instance.arrived, 1)

    def test_pages_render_with_phone_numbers_left_to_right(self):
        Lead.objects.filter(pk=self.mine.pk).update(phone_number="+201001234567")
        self.client.force_login(self.owner)
        html = self.client.get("/en/portal/leads/").content.decode()
        self.assertIn('<span dir="ltr" class="tabular-nums">+201001234567</span>', html)
        self.assertNotIn(self.theirs.code, html)
        detail = self.client.get(f"/en/portal/leads/{self.mine.pk}/").content.decode()
        self.assertIn('dj-change="assign"', detail)
        arabic = self.client.get(f"/ar/portal/leads/{self.mine.pk}/").content.decode()
        self.assertIn('dir="rtl"', arabic)
        self.client.force_login(self.member)
        self.assertNotIn('dj-change="assign"', self.client.get("/en/portal/leads/").content.decode())

    def test_detail_handlers_check_capabilities(self):
        services.assign(self.owner, self.mine.pk, self.member.pk)
        client = live(LeadDetailView, self.member, f"/en/portal/leads/{self.mine.pk}/", pk=self.mine.pk)
        self.assertFalse(client.send_event("assign", value=str(self.member.pk))["success"])
        client.send_event("set_stage", value=Stage.SITE_VISIT)
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.stage, Stage.SITE_VISIT)
        client.send_event("add_note", note="Visit booked.")
        self.assertTrue(LeadEvent.objects.filter(lead=self.mine, note="Visit booked.").exists())
        owner = live(LeadDetailView, self.owner, f"/en/portal/leads/{self.mine.pk}/", pk=self.mine.pk)
        owner.send_event("assign", value=str(self.colleague.pk))
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.assigned_to, self.colleague)

    def test_no_internal_data_reaches_the_broker(self):
        self.client.force_login(self.owner)
        html = self.client.get(f"/en/portal/leads/{self.mine.pk}/").content.decode()
        for secret in (self.ADSET, "act_1234567890", self.mine.draw.seed):
            self.assertNotIn(secret, html)


class UploadTests(LeadSetup):
    URL = "/en/back-office/leads/upload/"

    def csv(self, text, name="batch.csv"):
        return SimpleUploadedFile(name, text.encode("utf-8"), content_type="text/csv")

    def test_only_people_who_upload_batches_open_the_page(self):
        for user, status in ((self.buyer, 200), (self.lead_buyer, 200), (self.content, 403), (self.owner, 403)):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.URL).status_code, status)
        with self.assertRaises(PermissionDenied):
            services.import_batch(self.owner, self.csv("full_name,phone_number\nA,+201000000001\n"), f"pool:{self.pool.pk}")

    def test_a_broken_row_saves_nothing(self):
        text = "full_name,phone_number,email\nHana,+201000000001,h@x.test\n,+201000000002,\nOmar,abc,bad-email\n"
        with self.assertRaises(ValidationError) as caught:
            services.import_batch(self.buyer, self.csv(text), f"pool:{self.pool.pk}")
        messages = caught.exception.message_dict["file"]
        self.assertEqual(len(messages), 2)
        self.assertIn("Row 3", messages[0])
        self.assertIn("Row 4", messages[1])
        self.assertFalse(Lead.objects.exists())

    def test_a_pool_batch_is_drawn_lead_by_lead_and_a_campaign_batch_goes_to_its_office(self):
        text = "full_name,phone_number,unit\n" + "".join(f"Lead {n},+2010000000{n:02d},Villa\n" for n in range(20))
        batch = services.import_batch(self.buyer, self.csv(text), f"pool:{self.pool.pk}")
        self.assertEqual(batch.row_count, 20)
        self.assertEqual(Lead.objects.filter(batch=batch, is_organic=True, source=Source.ORGANIC).count(), 20)
        self.assertEqual(RoutingDrawLog.objects.filter(lead__batch=batch).count(), 20)
        self.assertEqual(Lead.objects.filter(batch=batch).first().answers, {"unit": "Villa"})
        solo = self.live_campaign(self.nour, "20", adset="6009_0001", destination=Destination.LANDING_PAGE)
        second = services.import_batch(self.buyer, self.csv("name,phone\nA,+201000000001\n"), f"campaign:{solo.pk}")
        self.assertEqual(Lead.objects.get(batch=second).office, self.nour)

    def test_the_page_reports_errors_and_success(self):
        self.client.force_login(self.buyer)
        response = self.client.post(self.URL, {"target": f"pool:{self.pool.pk}", "file": self.csv("full_name\nA\n")})
        self.assertContains(response, "full_name and phone_number")
        response = self.client.post(
            self.URL, {"target": f"pool:{self.pool.pk}", "file": self.csv("full_name,phone_number\nA,+201000000001\n")}
        )
        self.assertRedirects(response, f"{self.URL}?done=1", fetch_redirect_response=False)
        self.assertContains(self.client.get(f"{self.URL}?done=1"), "1 leads delivered")


class StagingAdminTests(LeadSetup):
    def test_waiting_leads_show_ids_only_and_route_again_needs_master_data(self):
        self.deliver("lead-x", adset="6009_8841", full_name="Secret Person", phone="+201009999999")
        url = "/en/admin/leads/inboundlead/"
        self.client.force_login(self.lead_buyer)
        html = self.client.get(url).content.decode()
        self.assertIn("lead-x", html)
        self.assertNotIn("Secret Person", html)
        self.assertNotIn("+201009999999", html)
        change = self.client.get(f"{url}{InboundLead.objects.get().pk}/change/").content.decode()
        self.assertNotIn("Secret Person", change)
        for user in (self.buyer, self.owner, self.content):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertNotEqual(self.client.get(url).status_code, 200)
        with self.assertRaises(PermissionDenied):
            services.route_again(self.buyer, [InboundLead.objects.get().pk])
        self.assertEqual(services.route_again(self.lead_buyer, [InboundLead.objects.get().pk]), 1)
