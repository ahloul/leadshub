"""US-META-02: building campaigns on Meta on the platform's adops ad accounts.

SRS §4.1, §4.2, FR-6.10, FR-5.14, ROADMAP Q2. Meta is never called:
``meta_ads.sync.client_for`` is replaced by ``FakeMetaLauncher``. Who may
build is checked by the review queue (Task 7), not here.
"""

import dataclasses
import datetime
import importlib
import re
from decimal import Decimal
from unittest import mock

from django.apps import apps
from django.db.models import ProtectedError
from django.test import override_settings
from django.utils import timezone

from adops.models import BusinessManager, Health
from adops.test_utils import make_ad_account
from campaigns.integrations.base import IntegrationError
from campaigns.models import Campaign, Channel, Status
from creatives.models import AssetType
from creatives.test_utils import make_creative
from reviews.tests import ReviewSetup

from . import build
from .meta_ads.client import LaunchState, MetaError
from .models import MetaLaunch, new_name_key
from .test_utils import TEST_KEYS, FakeMetaLauncher, make_connected_bm

META_CLIENT = {"meta": "campaigns.integrations.meta.MetaClient"}
EXPIRED = MetaError("Error validating access token (Meta error 190)", token_rejected=True, token_invalid=True)


@TEST_KEYS
@override_settings(META_EGP_PER_USD=Decimal("50"))
class BuildSetup(ReviewSetup):
    """ReviewSetup's campaign (budget 30, platform cap 25.86) and a connected USD ad account."""

    def setUp(self):
        super().setUp()
        self.bm = make_connected_bm()
        self.account = make_ad_account(external_id="act_1001", business_manager=self.bm, currency="USD")
        self.meta = FakeMetaLauncher()
        patcher = mock.patch("ad_channels.meta_ads.sync.client_for", self.meta)
        patcher.start()
        self.addCleanup(patcher.stop)
        sleeper = mock.patch("ad_channels.build._sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    def build(self, **kwargs):
        kwargs.setdefault("ad_account", self.account)
        kwargs.setdefault("page_id", "p1")
        kwargs.setdefault("lead_form_id", "f1")
        return build.build(self.campaign, **kwargs)

    def set_campaign(self, **fields):
        Campaign.objects.filter(pk=self.campaign.pk).update(**fields)
        self.campaign.refresh_from_db()

    def stored(self):
        return MetaLaunch.objects.get(campaign=self.campaign)

    def launch(self, **fields):
        fields.setdefault("status", MetaLaunch.Status.BUILDING)
        return MetaLaunch.objects.create(
            campaign=self.campaign, ad_account=self.account, page_id="p1", page_name="Page",
            lead_form_id="f1", lead_form_name="Form", budget_kind=self.campaign.budget_kind,
            budget_usd=self.campaign.platform_budget_usd, **fields,
        )


class MetaLaunchModelTests(BuildSetup):
    def test_ad_account_in_use_cannot_be_deleted(self):
        self.launch()
        with self.assertRaises(ProtectedError):
            self.account.delete()

    def test_stale_build_after_five_minutes(self):
        launch = self.launch()
        self.assertFalse(launch.is_stale_build())
        self.assertTrue(launch.is_stale_build(timezone.now() + datetime.timedelta(minutes=6)))

    def test_existing_launch(self):
        self.assertIsNone(build.existing_launch(self.campaign))
        launch = self.launch()
        self.assertEqual(build.existing_launch(self.campaign), launch)


class MetaNameTests(BuildSetup):
    """Each build's names on Meta are its own (2026-12-16: an old "LH-C-0002" ad set was reused)."""

    def test_meta_name_joins_code_title_and_key(self):
        launch = self.launch(title="Spring push", name_key="3f9a2c")
        self.assertEqual(launch.meta_name, f"{self.campaign.code} · Spring push · 3f9a2c")

    def test_meta_name_skips_a_blank_title(self):
        launch = self.launch(name_key="3f9a2c")
        self.assertEqual(launch.meta_name, f"{self.campaign.code} · 3f9a2c")

    def test_new_key_is_six_hex_characters(self):
        self.assertRegex(new_name_key(), r"^[0-9a-f]{6}$")
        self.assertNotEqual(new_name_key(), new_name_key())

    def test_existing_launch_gets_a_key(self):
        launch = self.launch()
        self.assertEqual(launch.name_key, "")
        migration = importlib.import_module("ad_channels.migrations.0005_metalaunch_title_name_key")
        migration.give_keys(apps, None)
        launch.refresh_from_db()
        self.assertTrue(re.fullmatch(r"[0-9a-f]{6}", launch.name_key))


class BuildTests(BuildSetup):
    def test_build_creates_everything_paused_then_activates(self):
        launch = self.build(launched_by=self.buyer)
        order = [name for name, _ in self.meta.calls if name.startswith(("create_", "set_status", "upload_"))]
        self.assertEqual(order, ["create_campaign", "create_adset", "upload_image", "create_ad_creative",
                                 "create_ad", "set_status", "set_status", "set_status"])
        activated = [c["object_id"] for c in self.meta.called("set_status")]
        self.assertEqual(activated, [launch.ads[0]["ad_id"], launch.meta_adset_id, launch.meta_campaign_id])
        self.assertTrue(all(c["status"] == "ACTIVE" for c in self.meta.called("set_status")))
        self.assertEqual(launch.status, MetaLaunch.Status.ACTIVE)
        self.assertEqual(launch.launched_by, self.buyer)
        self.assertEqual((launch.page_name, launch.instagram_actor_id, launch.lead_form_name),
                         ("LeadsHub Homes", "ig1", "Buyers form"))
        self.assertEqual(self.meta.called("create_campaign")[0], {"account_id": "act_1001", "name": launch.meta_name})
        self.assertEqual(self.meta.tokens[0], self.bm.get_token())

    def test_build_never_changes_the_campaign_request(self):
        before = self.campaign.status
        self.build()
        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, before)

    def test_the_platform_cap_is_the_default_not_a_limit(self):
        """ROADMAP Q2 gives the default; the buyer may go above it (owner, 2026-12-15)."""
        self.set_campaign(budget_usd=Decimal("116.00"))
        self.assertEqual(build.default_settings(self.campaign).budget_usd, Decimal("100.00"))
        settings = dataclasses.replace(build.default_settings(self.campaign), budget_usd=Decimal("150"))
        self.build(settings=settings)
        self.assertEqual(self.meta.called("create_adset")[0]["budget_cents"], 15000)

    def test_build_refused_on_an_unsubscribed_page(self):
        """§4.3: a Page without the leadgen subscription would lose every lead (decided 2026-12-17)."""
        self.meta.subscribed = set()
        with self.assertRaisesMessage(
            build.LaunchError, "This Page doesn't send its leads to LeadsHub. Reconnect BM One with Facebook first."
        ):
            self.build()
        self.assertFalse(MetaLaunch.objects.filter(campaign=self.campaign).exists())
        self.assertEqual(self.meta.called("create_campaign"), [])

    def test_build_refused_when_the_subscription_check_fails(self):
        self.meta.fail_on["page_subscribed"] = EXPIRED
        with self.assertRaisesMessage(build.LaunchError, str(EXPIRED)):
            self.build()
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.INVALID)
        self.assertFalse(MetaLaunch.objects.filter(campaign=self.campaign).exists())

    def test_google_campaign_is_refused(self):
        self.set_campaign(channel=Channel.GOOGLE)
        with self.assertRaises(build.LaunchError):
            self.build()

    def test_second_build_while_building_is_refused(self):
        self.launch(status=MetaLaunch.Status.BUILDING)
        with self.assertRaisesMessage(build.LaunchError, "already being built"):
            self.build()

    def test_a_campaign_already_on_meta_is_refused(self):
        self.build()
        with self.assertRaisesMessage(build.LaunchError, "already on Meta"):
            self.build()

    def test_stale_building_can_resume(self):
        launch = self.launch(status=MetaLaunch.Status.BUILDING)
        MetaLaunch.objects.filter(pk=launch.pk).update(updated_at=timezone.now() - datetime.timedelta(minutes=6))
        self.assertEqual(self.build().status, MetaLaunch.Status.ACTIVE)

    def test_an_account_deleted_while_meta_answers_is_refused(self):
        """§4.2: a delete confirmed during the build's Meta calls wins; nothing is created on Meta."""
        from adops import services as adops_services

        list_lead_forms = self.meta.list_lead_forms

        def delete_meanwhile(page_id):
            adops_services.delete_ad_accounts(self.lead, [self.account.pk])
            return list_lead_forms(page_id)

        self.meta.list_lead_forms = delete_meanwhile
        with self.assertRaisesMessage(build.LaunchError, "ad account"):
            self.build()
        self.assertFalse(MetaLaunch.objects.filter(campaign=self.campaign).exists())
        self.assertEqual(self.meta.called("create_campaign"), [])

    def test_disabled_or_unconnected_account_is_refused(self):
        self.account.health = Health.DISABLED
        self.account.save()
        with self.assertRaisesMessage(build.LaunchError, "ad account"):
            self.build()
        self.account.health = Health.HEALTHY
        self.account.save()
        BusinessManager.objects.filter(pk=self.bm.pk).update(token_status=BusinessManager.TokenStatus.INVALID)
        with self.assertRaisesMessage(build.LaunchError, "Reconnect"):
            self.build()
        self.assertEqual(self.meta.calls, [])
        self.assertFalse(MetaLaunch.objects.exists())

    def test_google_account_is_refused(self):
        google = make_ad_account("google")
        with self.assertRaisesMessage(build.LaunchError, "ad account"):
            self.build(ad_account=google)

    def test_unknown_page_or_form_is_refused(self):
        with self.assertRaisesMessage(build.LaunchError, "page"):
            self.build(page_id="p-other")
        with self.assertRaisesMessage(build.LaunchError, "form"):
            self.build(lead_form_id="f-other")
        self.assertEqual(self.meta.called("create_campaign"), [])

    def test_expired_creative_is_refused_by_name(self):
        self.creative.offer_expires_on = timezone.localdate() - datetime.timedelta(days=1)
        self.creative.save()
        with self.assertRaisesMessage(build.LaunchError, "O West launch"):
            self.build()

    def test_carousel_creative_is_refused(self):
        self.creative.asset_type = AssetType.CAROUSEL
        self.creative.save()
        with self.assertRaisesMessage(build.LaunchError, "O West launch"):
            self.build()

    def test_past_start_starts_now(self):
        self.set_campaign(starts_on=timezone.localdate() - datetime.timedelta(days=3))
        before = timezone.now()
        self.build()
        self.assertGreaterEqual(self.meta.called("create_adset")[0]["start"], before)

    def test_future_start_starts_that_morning_in_cairo(self):
        self.build()
        start = timezone.localtime(self.meta.called("create_adset")[0]["start"])
        self.assertEqual((start.date(), start.hour), (self.campaign.starts_on, 0))

    def test_lifetime_budget_without_end_is_refused(self):
        self.set_campaign(budget_kind="lifetime", ends_on=None)
        with self.assertRaisesMessage(build.LaunchError, "last day"):
            self.build()

    def test_failure_mid_build_resumes_without_duplicates(self):
        self.meta.fail_on["create_ad"] = MetaError("Temporary problem (Meta error 2)")
        with self.assertRaisesMessage(build.LaunchError, "Temporary problem"):
            self.build()
        failed = self.stored()
        self.assertEqual(failed.status, MetaLaunch.Status.BUILD_FAILED)
        self.assertIn("Temporary problem", failed.last_error)
        self.assertTrue(failed.meta_campaign_id and failed.meta_adset_id)

        launch = self.build()
        self.assertEqual((launch.status, launch.last_error), (MetaLaunch.Status.ACTIVE, ""))
        for method in ("create_campaign", "create_adset", "upload_image", "create_ad_creative"):
            self.assertEqual(len(self.meta.called(method)), 1, method)

    def test_resume_keeps_the_account_once_meta_objects_exist(self):
        self.meta.fail_on["create_adset"] = MetaError("boom")
        with self.assertRaises(build.LaunchError):
            self.build()
        other = make_ad_account(external_id="act_2002", business_manager=self.bm, currency="USD")
        with self.assertRaisesMessage(build.LaunchError, "act_1001"):
            self.build(ad_account=other)

    def titled(self, title):
        return dataclasses.replace(build.default_settings(self.campaign), title=title)

    def test_objects_are_named_with_title_and_key(self):
        launch = self.build(settings=self.titled("Spring push"))
        self.assertEqual(launch.title, "Spring push")
        self.assertRegex(launch.meta_name, rf"^{self.campaign.code} · Spring push · [0-9a-f]{{6}}$")
        self.assertEqual(self.meta.called("create_campaign")[0]["name"], launch.meta_name)
        self.assertEqual(self.meta.called("create_adset")[0]["name"], launch.meta_name)
        for ad in self.meta.called("create_ad"):
            self.assertTrue(ad["name"].startswith(f"{launch.meta_name} · "))

    def test_lost_response_reuses_this_builds_campaign_by_name(self):
        self.meta.fail_on["create_adset"] = MetaError("boom")
        with self.assertRaises(build.LaunchError):
            self.build()
        launch = self.stored()
        # Meta made the campaign but its reply was lost: no ID was saved.
        self.meta.existing[("campaigns", launch.meta_name)] = "c99"
        MetaLaunch.objects.filter(pk=launch.pk).update(meta_campaign_id="")
        launch = self.build()
        self.assertEqual(launch.meta_campaign_id, "c99")
        self.assertEqual(len(self.meta.called("create_campaign")), 1)

    def test_a_bare_code_is_never_reused(self):
        """Another database's or an earlier build's "LH-C-0002" (the Nov 22 ad set, 2026-12-16)."""
        self.meta.existing[("campaigns", self.campaign.code)] = "c99"
        self.meta.existing[("adsets", self.campaign.code)] = "s99"
        launch = self.build()
        self.assertNotIn(launch.meta_campaign_id, ("c99", ""))
        self.assertNotIn(launch.meta_adset_id, ("s99", ""))

    def test_adset_lookup_stays_inside_its_campaign(self):
        launch = self.build()
        lookups = {call["edge"]: call["parent_id"] for call in self.meta.called("find_by_name")}
        self.assertEqual(lookups, {"campaigns": "act_1001", "adsets": launch.meta_campaign_id})

    def test_title_is_fixed_once_the_build_started(self):
        self.meta.fail_on["create_adset"] = MetaError("boom")
        with self.assertRaises(build.LaunchError):
            self.build(settings=self.titled("Spring push"))
        with self.assertRaisesMessage(build.LaunchError, "Discard the build to rename it"):
            self.build(settings=self.titled("Summer push"))
        self.assertEqual(self.stored().title, "Spring push")

    def test_resume_keeps_the_title_and_key(self):
        self.meta.fail_on["create_adset"] = MetaError("boom")
        with self.assertRaises(build.LaunchError):
            self.build(settings=self.titled("Spring push"))
        first = self.stored().meta_name
        self.assertEqual(self.build().meta_name, first)

    def test_title_errors(self):
        today = timezone.localdate()
        blank = build.settings_errors(self.campaign, self.titled("   "), today)
        self.assertIn("Name the campaign for Meta.", [str(e) for e in blank])
        long = build.settings_errors(self.campaign, self.titled("x" * 101), today)
        self.assertIn("Keep the name to 100 characters.", [str(e) for e in long])
        fits = [str(e) for e in build.settings_errors(self.campaign, self.titled("x" * 100), today)]
        self.assertNotIn("Keep the name to 100 characters.", fits)

    def test_expired_token_marks_the_business_manager_invalid(self):
        self.meta.fail_on["create_campaign"] = EXPIRED
        with self.assertRaises(build.LaunchError):
            self.build()
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.INVALID)
        self.assertEqual(self.stored().status, MetaLaunch.Status.BUILD_FAILED)

    def test_a_permission_error_keeps_the_token(self):
        self.meta.fail_on["create_campaign"] = MetaError("No permission (Meta error 200)", token_rejected=True)
        with self.assertRaises(build.LaunchError):
            self.build()
        self.bm.refresh_from_db()
        self.assertEqual(self.bm.token_status, BusinessManager.TokenStatus.VALID)

    def test_reel_waits_for_processing(self):
        self.creative.asset_type = AssetType.REEL
        self.creative.save()
        launch = self.build()
        self.assertEqual(self.meta.called("create_ad_creative")[0]["video_id"], launch.ads[0]["video_id"])
        self.assertEqual(self.meta.called("create_ad_creative")[0]["image_url"], "https://thumb.test/v.jpg")

    def test_reel_still_processing_fails_resumably(self):
        self.creative.asset_type = AssetType.REEL
        self.creative.save()
        self.meta.video_ready_answer = False
        with self.assertRaisesMessage(build.LaunchError, "still processing"):
            self.build()
        self.assertLessEqual(sum(call.args[0] for call in self.sleep.call_args_list), 60)
        self.meta.video_ready_answer = True
        self.build()
        self.assertEqual(len(self.meta.called("upload_video")), 1)

    def test_missing_creative_file_fails_resumably(self):
        self.creative.file.storage.delete(self.creative.file.name)
        with self.assertRaisesMessage(build.LaunchError, "O West launch"):
            self.build()
        self.assertEqual(self.stored().status, MetaLaunch.Status.BUILD_FAILED)

    def test_unexpected_error_marks_the_build_failed(self):
        with mock.patch.object(self.meta, "create_adset", side_effect=RuntimeError("bug")):
            with self.assertRaisesMessage(build.LaunchError, "Something went wrong"):
                self.build()
        self.assertEqual(self.stored().status, MetaLaunch.Status.BUILD_FAILED)

    def test_no_interest_matches_builds_country_only(self):
        self.meta.interests = {}
        launch = self.build()
        self.assertEqual(self.meta.called("create_adset")[0]["targeting"], {"geo_locations": {"countries": ["EG"]}})
        self.assertEqual(launch.skipped_interests, ["Real estate", "Compounds"])

    def test_matched_interests_are_sent_never_age_or_gender(self):
        """FR-5.14."""
        self.build()
        targeting = self.meta.called("create_adset")[0]["targeting"]
        self.assertEqual(targeting["flexible_spec"], [{"interests": [{"id": "600"}, {"id": "700"}]}])
        for banned in ("age_min", "age_max", "genders", "zips"):
            self.assertNotIn(banned, targeting)

    def test_budget_cents_round_half_up(self):
        self.assertEqual(build.meta_minor_units(Decimal("30.005"), Decimal("1")), 3001)
        self.build()
        self.assertEqual(self.meta.called("create_adset")[0]["budget_cents"], 2586)  # 30 ÷ 1.16


class CurrencyTests(BuildSetup):
    def test_egp_account_gets_piastres_and_locks_the_rate(self):
        self.account.currency = "EGP"
        self.account.save()
        launch = self.build()
        self.assertEqual(self.meta.called("create_adset")[0]["budget_cents"], 129300)  # 25.86 × 50
        self.assertEqual((launch.currency, launch.fx_rate), ("EGP", Decimal("50")))
        self.assertEqual(self.meta.called("ad_account_currency"), [])  # adops already knows it

    def test_unknown_currency_is_asked_from_meta(self):
        self.account.currency = ""
        self.account.save()
        self.meta.currency = "EUR"
        with self.assertRaisesMessage(build.LaunchError, "EUR"):
            self.build()
        self.assertEqual(self.meta.called("create_campaign"), [])

    @override_settings(META_EGP_PER_USD=None)
    def test_egp_without_a_rate_is_refused_before_any_create(self):
        self.account.currency = "EGP"
        self.account.save()
        with self.assertRaisesMessage(build.LaunchError, "META_EGP_PER_USD"):
            self.build()
        self.assertEqual(self.meta.called("create_campaign"), [])

    def test_rate_stays_locked_when_building_again(self):
        self.account.currency = "EGP"
        self.account.save()
        self.meta.fail_on["create_ad"] = MetaError("Meta is down")
        with self.assertRaises(build.LaunchError):
            self.build()
        with override_settings(META_EGP_PER_USD=Decimal("60")):
            self.assertEqual(self.build().fx_rate, Decimal("50"))


class LaunchSettingsTests(BuildSetup):
    """The media buyer's settings inside the broker's approval; the request is never rewritten."""

    def settings(self, **changes):
        return dataclasses.replace(build.default_settings(self.campaign), **changes)

    def assert_refused(self, text, **changes):
        with self.assertRaisesMessage(build.LaunchError, text):
            self.build(settings=self.settings(**changes))
        self.assertEqual(self.meta.called("create_campaign"), [])

    def test_defaults_are_the_platform_cap_and_the_brokers_values(self):
        s = build.default_settings(self.campaign)
        self.assertEqual(s.budget_usd, Decimal("25.86"))
        self.assertEqual((s.starts_on, s.ends_on), (self.campaign.starts_on, None))
        self.assertEqual(s.interests, ("Real estate", "Compounds"))
        self.assertEqual(s.creative_ids, (self.creative.pk,))

    def test_build_uses_the_edited_values_and_keeps_the_request(self):
        other = make_creative("O West reel", project=self.project, offer="5% DP · 10-yr plan")
        self.campaign.creatives.add(other)
        self.set_campaign(ends_on=self.campaign.starts_on + datetime.timedelta(days=30))
        end = self.campaign.starts_on + datetime.timedelta(days=10)
        launch = self.build(settings=self.settings(budget_usd=Decimal("20"), ends_on=end,
                                                   interests=("Compounds",), creative_ids=(other.pk,)))
        self.assertEqual((launch.budget_usd, launch.ends_on, launch.interests, launch.creative_ids),
                         (Decimal("20.00"), end, ["Compounds"], [other.pk]))
        self.assertEqual(self.meta.called("create_adset")[0]["budget_cents"], 2000)
        self.campaign.refresh_from_db()
        self.assertEqual((self.campaign.budget_usd, self.campaign.ends_on),
                         (Decimal("30"), self.campaign.starts_on + datetime.timedelta(days=30)))

    def test_refusals(self):
        start = self.campaign.starts_on
        self.assert_refused("at least 1 USD", budget_usd=Decimal("0.5"))
        self.assert_refused("Choose at least one creative", creative_ids=())
        self.assert_refused("only creatives on this campaign", creative_ids=(self.creative.pk + 999,))
        self.assert_refused("at most 25 interests", interests=tuple(f"i{n}" for n in range(26)))
        self.assert_refused("budget in USD", budget_usd=Decimal("1e20"))
        self.assert_refused("within the next 5 years", starts_on=start + datetime.timedelta(days=6 * 365))

    def test_the_brokers_dates_dont_limit_the_buyer(self):
        """Owner, 2026-12-15: the broker's request limits nothing in the buyer's build."""
        broker_end = self.campaign.starts_on + datetime.timedelta(days=10)
        self.set_campaign(ends_on=broker_end)
        today = timezone.localdate()
        launch = self.build(settings=self.settings(
            starts_on=today, ends_on=broker_end + datetime.timedelta(days=20), budget_usd=Decimal("40")))
        self.assertEqual((launch.starts_on, launch.ends_on, launch.budget_usd),
                         (today, broker_end + datetime.timedelta(days=20), Decimal("40.00")))

    def test_the_buyer_may_leave_out_the_last_day(self):
        self.set_campaign(ends_on=self.campaign.starts_on + datetime.timedelta(days=10))
        launch = self.build(settings=self.settings(ends_on=None))
        self.assertIsNone(launch.ends_on)

    def test_meta_rules_still_apply(self):
        today = timezone.localdate()
        self.assert_refused("The last day has passed", starts_on=today - datetime.timedelta(days=3),
                            ends_on=today - datetime.timedelta(days=1))
        self.assert_refused("on or before the last day", starts_on=today + datetime.timedelta(days=5),
                            ends_on=today + datetime.timedelta(days=2))

    def test_changed_settings_after_the_ad_set_exists_are_refused(self):
        self.meta.fail_on["create_ad"] = MetaError("Meta is down")
        with self.assertRaises(build.LaunchError):
            self.build(settings=self.settings(budget_usd=Decimal("20")))
        with self.assertRaisesMessage(build.LaunchError, "Discard the build"):
            self.build(settings=self.settings(budget_usd=Decimal("25")))
        launch = self.build()  # no settings: the saved ones
        self.assertEqual((launch.status, launch.budget_usd), (MetaLaunch.Status.ACTIVE, Decimal("20.00")))


class BuildOptionsTests(BuildSetup):
    def test_lists_only_usable_connected_accounts(self):
        make_ad_account(external_id="act_3003", business_manager=self.bm, health=Health.DISABLED)
        make_ad_account(external_id="act_4004")  # its Business Manager isn't connected
        options = build.build_options(self.campaign)
        self.assertEqual(options.accounts, [self.account])
        self.assertEqual(options.pages, [])
        options = build.build_options(self.campaign, ad_account=self.account, page_id="p1")
        self.assertEqual(([p.id for p in options.pages], [f.id for f in options.forms]), (["p1"], ["f1"]))
        self.assertEqual(options.problems, [])

    def test_accounts_loaded_by_connecting_are_offered(self):
        """The 2026-12-15 bug: a connected manager's accounts must reach the build form (US-META-01)."""
        from .meta_ads import sync
        from .test_utils import account, meta_patches

        fake = meta_patches(self)
        fake.accounts["111"] = [account("act_5005"), account("act_6006", status=2)]
        sync.load_ad_accounts(self.bm)
        offered = {a.external_id for a in build.build_options(self.campaign).accounts}
        self.assertEqual(offered, {"act_1001", "act_5005"})

    def test_an_unsubscribed_page_is_a_problem_and_offers_no_forms(self):
        self.meta.subscribed = set()
        options = build.build_options(self.campaign, ad_account=self.account, page_id="p1")
        self.assertEqual(
            [str(p) for p in options.problems],
            ["This Page doesn't send its leads to LeadsHub. Reconnect BM One with Facebook first."],
        )
        self.assertEqual(options.forms, [])
        self.assertEqual(self.meta.called("list_lead_forms"), [])

    def test_page_without_forms_and_meta_errors_are_problems(self):
        self.meta.forms = {}
        options = build.build_options(self.campaign, ad_account=self.account, page_id="p1")
        self.assertTrue(any("lead form" in str(p) for p in options.problems))
        self.meta.fail_on["list_pages"] = MetaError("Meta is down")
        options = build.build_options(self.campaign, ad_account=self.account)
        self.assertIn("Meta is down", " ".join(map(str, options.problems)))

    def test_own_account_needs_the_brokers_verified_page(self):
        self.set_campaign(destination="own_account", connected_account=None)
        options = build.build_options(self.campaign, ad_account=self.account)
        self.assertIn("isn't verified", " ".join(map(str, options.problems)))


class DiscardTests(BuildSetup):
    def fail(self):
        self.meta.fail_on["create_ad"] = MetaError("boom")
        with self.assertRaises(build.LaunchError):
            self.build()

    def test_discard_deletes_on_meta(self):
        self.fail()
        campaign_id = self.stored().meta_campaign_id
        build.discard_build(self.campaign)
        self.assertEqual(self.meta.called("delete_object"), [{"object_id": campaign_id}])
        self.assertFalse(MetaLaunch.objects.exists())

    def test_discard_failure_keeps_the_record_with_the_error(self):
        self.fail()
        self.meta.fail_on["delete_object"] = MetaError("Can't delete now")
        with self.assertRaisesMessage(build.LaunchError, "Can't delete now"):
            build.discard_build(self.campaign)
        self.assertIn("Can't delete now", self.stored().last_error)

    def test_an_active_launch_is_not_discarded(self):
        self.build()
        with self.assertRaises(build.LaunchError):
            build.discard_build(self.campaign)

    def test_build_during_discard_is_refused(self):
        self.fail()
        seen = []

        def build_meanwhile(object_id):
            try:
                self.build()
            except build.LaunchError as error:
                seen.append(str(error))

        with mock.patch.object(self.meta, "delete_object", side_effect=build_meanwhile):
            build.discard_build(self.campaign)
        self.assertEqual(len(seen), 1)
        self.assertIn("already being built", seen[0])


@override_settings(AD_PLATFORM_CLIENTS=META_CLIENT)
class MetaClientLaunchTests(BuildSetup):
    """``campaigns.integrations.client_for("meta")``: the AdPlatformClient contract (base.py)."""

    def network(self):
        from campaigns.integrations import client_for

        return client_for("meta")

    def test_builds_on_network(self):
        from campaigns.integrations.base import AdPlatformClient

        self.assertTrue(self.network().builds_on_network)
        self.assertFalse(AdPlatformClient("google").builds_on_network)

    def test_launch_returns_the_ad_set_id(self):
        adset_id = self.network().launch(self.campaign, ad_account=self.account, page_id="p1", lead_form_id="f1")
        self.assertEqual(adset_id, self.stored().meta_adset_id)

    def test_launch_failure_is_an_integration_error(self):
        with self.assertRaisesMessage(IntegrationError, "page"):
            self.network().launch(self.campaign, ad_account=self.account, page_id="nope", lead_form_id="f1")

    def test_pause_resume_end_send_the_status_and_keep_the_request(self):
        launch = self.build()
        self.meta.calls.clear()
        before = Campaign.objects.get(pk=self.campaign.pk).status
        client = self.network()
        client.pause(self.campaign)
        client.pause(self.campaign)  # already paused: no call
        client.resume(self.campaign)
        client.end(self.campaign)
        self.assertEqual([(c["object_id"], c["status"]) for c in self.meta.called("set_status")],
                         [(launch.meta_campaign_id, s) for s in ("PAUSED", "ACTIVE", "ARCHIVED")])
        self.assertEqual(self.stored().status, MetaLaunch.Status.ARCHIVED)
        self.assertEqual(Campaign.objects.get(pk=self.campaign.pk).status, before)
        client.end(self.campaign)  # already ended: no call
        self.assertEqual(len(self.meta.called("set_status")), 3)

    def test_can_switch_only_a_campaign_running_on_meta(self):
        from campaigns.integrations.base import AdPlatformClient

        client = self.network()
        self.assertFalse(client.can_switch(self.campaign))  # no build: set up by hand
        self.build()
        self.assertTrue(client.can_switch(self.campaign))
        client.pause(self.campaign)
        self.assertTrue(client.can_switch(self.campaign))
        client.end(self.campaign)
        self.assertFalse(client.can_switch(self.campaign))  # archived
        self.assertFalse(AdPlatformClient("meta").can_switch(self.campaign))

    def test_a_campaign_built_by_hand_is_left_alone(self):
        """No MetaLaunch: the media buyer set it up in Ads Manager, so there is nothing to switch."""
        client = self.network()
        client.pause(self.campaign)
        client.end(self.campaign)
        self.assertEqual(self.meta.calls, [])

    def test_a_stopped_or_failed_status_change_is_an_integration_error(self):
        self.build()
        self.meta.fail_on["set_status"] = MetaError("Meta is down")
        with self.assertRaisesMessage(IntegrationError, "Meta is down"):
            self.network().pause(self.campaign)
        self.assertEqual(self.stored().status, MetaLaunch.Status.ACTIVE)
        self.assertIn("Meta is down", self.stored().last_error)


class ManageLaunchTests(BuildSetup):
    def setUp(self):
        super().setUp()
        self.set_campaign(ends_on=self.campaign.starts_on + datetime.timedelta(days=30))
        self.launched = self.build()
        self.meta.calls.clear()

    def test_budget_change_is_not_limited_by_the_broker(self):
        """Owner, 2026-12-15: above the platform cap and after the broker's last day."""
        end = self.campaign.ends_on + datetime.timedelta(days=5)
        launch = build.change_budget(self.campaign, budget_usd=Decimal("60"), ends_on=end)
        self.assertEqual((launch.budget_usd, launch.ends_on), (Decimal("60.00"), end))
        launch = build.change_budget(self.campaign, budget_usd=Decimal("50"), ends_on=None)
        self.assertIsNone(launch.ends_on)

    def test_budget_change_is_sent_with_the_end(self):
        end = self.campaign.starts_on + datetime.timedelta(days=5)
        launch = build.change_budget(self.campaign, budget_usd=Decimal("20"), ends_on=end)
        call = self.meta.called("update_adset")[0]
        self.assertEqual((call["budget_cents"], timezone.localtime(call["end"]).date()),
                         (2000, end + datetime.timedelta(days=1)))
        self.assertEqual((launch.budget_usd, launch.ends_on), (Decimal("20.00"), end))

    def test_refresh_shows_changes_made_in_ads_manager(self):
        self.meta.state = LaunchState(campaign_status="PAUSED", adset_status="PAUSED", budget_cents=1500, end=None)
        launch = build.refresh(self.campaign)
        self.assertEqual((launch.status, launch.budget_usd, launch.meta_status),
                         (MetaLaunch.Status.PAUSED, Decimal("15.00"), "PAUSED"))

    def test_actions_on_a_campaign_not_on_meta_raise(self):
        MetaLaunch.objects.all().delete()
        for call in (lambda: build.refresh(self.campaign),
                     lambda: build.change_budget(self.campaign, budget_usd=Decimal("1"), ends_on=None)):
            with self.assertRaisesMessage(build.LaunchError, "isn't running on Meta"):
                call()


class StatusUnchangedTests(BuildSetup):
    def test_campaign_status_stays_as_the_caller_left_it(self):
        """base.py: the integration never moves ``Campaign.status``."""
        self.assertNotEqual(self.campaign.status, Status.LIVE)
        self.build()
        self.assertNotEqual(Campaign.objects.get(pk=self.campaign.pk).status, Status.LIVE)
