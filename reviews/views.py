"""The review queue for media buyers and their lead (SRS §4.1; ROADMAP M4).

- ``ReviewQueueView`` /back-office/queue/: open tasks, most urgent first, with
  live countdowns to the 4-hour limit (FR-6.7), the filters (?show=mine,
  unassigned, near_breach), the open and breach counts and the median
  decision time. Below them, approved campaigns still waiting for launch.
- ``ReviewTaskView`` /back-office/queue/<id>/: everything the broker chose,
  with the internal targeting, then assign (the lead), take, approve or ask
  for changes; once approved, the brief and "Create campaign" (ROADMAP Q30)
  on a healthy ad account, the least loaded suggested (FR-6.11). A relaunch
  task (FR-6.12) has its brief at once and "Record relaunch" instead.
- ``BriefDownloadView`` /back-office/queue/<id>/brief.json: the brief as a file.

Guards (AGENTS.md, "Permission setup"): the pages need the back office and
``review_campaign_tasks``; assigning needs ``assign_campaign_tasks``. The
rules, including who may decide which task, are in ``reviews.services``.
"""

import datetime
import json
from decimal import Decimal, InvalidOperation

from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.utils import translation
from django.utils.translation import gettext as _
from django.views import View
from djust import LiveView
from djust import decorators as live
from djust.auth import LoginRequiredLiveViewMixin

from ad_channels import build as meta_build
from adops import selectors as adops_selectors
from campaigns.integrations import client_for
from leadshub.live import PageLanguageMixin

from . import briefs, selectors, services
from .models import Kind, TaskStatus

BACK_OFFICE = services.BACK_OFFICE
REVIEW = services.REVIEW
ASSIGN = services.ASSIGN


def _param(params, key):
    value = params.get(key, "")
    if isinstance(value, (list, tuple)):
        value = value[-1] if value else ""
    return str(value).strip()


def _messages(error):
    if hasattr(error, "error_dict"):
        return {field: " ".join(errors[0].messages) for field, errors in error.error_dict.items()}
    return " ".join(error.messages)


class ReviewQueueView(
    LoginRequiredLiveViewMixin,
    PermissionRequiredMixin,
    PageLanguageMixin,
    LiveView,
):
    template_name = "reviews/queue.html"
    permission_required = [BACK_OFFICE, REVIEW]
    # Refresh the list and counts while the page is open (djust's server tick).
    tick_interval = 15000

    def mount(self, request, **kwargs):
        super().mount(request, **kwargs)
        self._apply(request.GET)

    def handle_params(self, params, uri):
        self._apply(params)

    def handle_tick(self):
        """Nothing to change: the next render reads the queue again."""

    def _apply(self, params):
        show = _param(params, "show")
        self.show = show if show in selectors.Show.VALUES else selectors.Show.ALL

    def get_context_data(self, **kwargs):
        user = self.request.user
        now = timezone.now()
        can_assign = user.has_perm(ASSIGN)
        self.tasks = list(selectors.open_tasks(show=self.show, user=user, now=now)[:200])
        self.waiting = list(
            selectors.awaiting_deployment(user=None if can_assign else user)[:50]
        )
        context = super().get_context_data(**kwargs)
        spread = selectors.account_spread()
        context.update(
            {
                # FR-6.11: warn when the Meta accounts are spread too thin.
                "spread": {
                    "below_minimum": spread.below_minimum,
                    "healthy_accounts": spread.healthy_accounts,
                    "business_managers": spread.business_managers,
                    "min_accounts": spread.min_accounts,
                    "min_business_managers": spread.min_business_managers,
                },
                "counts": selectors.counts(user=user, now=now),
                "stats": selectors.decision_stats(now=now),
                "can_assign": can_assign,
                "filters": [
                    (selectors.Show.ALL, _("All open")),
                    (selectors.Show.MINE, _("Mine")),
                    (selectors.Show.UNASSIGNED, _("Unassigned")),
                    (selectors.Show.NEAR_BREACH, _("Near breach")),
                ],
            }
        )
        return context

    @live.permission_required(REVIEW)
    @live.event_handler()
    def set_show(self, value: str = "", **kwargs):
        self._apply({"show": value})
        self.live_patch(params={"show": self.show} if self.show else {})


class ReviewTaskView(
    LoginRequiredLiveViewMixin,
    PermissionRequiredMixin,
    PageLanguageMixin,
    LiveView,
):
    template_name = "reviews/task.html"
    permission_required = [BACK_OFFICE, REVIEW]

    def mount(self, request, pk=0, **kwargs):
        super().mount(request, **kwargs)
        self.task_id = int(pk)
        self.notice = ""
        self.error = ""
        self.field_errors = {}
        self.reasons = ""
        self.external_id = ""
        self.network_campaign_id = ""
        self.ad_account = ""
        self.pool = ""
        # Build on Meta (US-META-02): the choices, then the settings form.
        self.meta_account_id = None
        self.meta_page_id = ""
        self.meta_form_id = ""
        self.building = False
        # Shown inside the Build on Meta section, next to the button: the page's
        # own error sits at the top, out of sight of the form (2026-12-15).
        self.meta_error = ""
        self._meta_options = None
        self.budget_usd = self.starts_on = self.ends_on = self.interests = self.meta_title = ""
        self.creative_ids = []
        self._load()
        self._resume_meta_build()

    def _load(self):
        task = selectors.task(self.task_id)
        if task is None:
            raise Http404
        self._task = task

    # Build on Meta (US-META-02, FR-6.10)

    def _meta_build_offered(self):
        task = self._task
        return (
            task.awaiting_deployment
            and services.may_decide(self.request.user, task)
            and client_for(task.campaign.channel).builds_on_network
        )

    def _resume_meta_build(self):
        """Fill the settings form; a failed build offers its own choices again, for one-click resume."""
        if not self._meta_build_offered():
            return
        launch = meta_build.existing_launch(self._task.campaign)
        if launch is not None:
            self.meta_account_id, self.meta_page_id, self.meta_form_id = (
                launch.ad_account_id, launch.page_id, launch.lead_form_id
            )
        self._fill_settings(meta_build.default_settings(self._task.campaign, launch))
        self._load_meta_options()

    def _fill_settings(self, settings):
        self.budget_usd = str(settings.budget_usd)
        self.starts_on = settings.starts_on.isoformat()
        self.ends_on = settings.ends_on.isoformat() if settings.ends_on else ""
        self.interests = "\n".join(settings.interests)
        self.creative_ids = [int(pk) for pk in settings.creative_ids]
        self.meta_title = settings.title

    def _take_form(self, fields):
        """Keep what the media buyer typed, so a refused build shows it again."""
        self.budget_usd = str(fields.get("budget_usd", "")).strip()[:20]
        self.starts_on = str(fields.get("starts_on", "")).strip()[:10]
        self.ends_on = str(fields.get("ends_on", "")).strip()[:10]
        self.interests = str(fields.get("interests", ""))[:5000]
        if "meta_title" in fields:  # A locked (disabled) field isn't sent: keep the saved name.
            self.meta_title = str(fields["meta_title"])[:200]
        # One checkbox per creative, named creative_<pk>: dj-submit keeps only
        # the last value of a repeated name.
        self.creative_ids = [int(key[9:]) for key, value in fields.items()
                             if key.startswith("creative_") and key[9:].isdigit() and value]

    def _parsed_settings(self):
        """The form as ``LaunchSettings``, or None when a value isn't a number or a date."""
        try:
            budget = Decimal(self.budget_usd)
            starts_on = datetime.date.fromisoformat(self.starts_on)
            ends_on = datetime.date.fromisoformat(self.ends_on) if self.ends_on else None
        except (InvalidOperation, ValueError):
            return None
        if not budget.is_finite():
            return None
        return meta_build.LaunchSettings(
            budget_usd=budget, starts_on=starts_on, ends_on=ends_on,
            interests=tuple(self.interests.splitlines()), creative_ids=tuple(self.creative_ids),
            title=self._saved_meta_title() or self.meta_title,
        )

    def _saved_meta_title(self):
        """A started build's name, fixed (ad_channels.build._claim): it wins over what this tab last saw."""
        launch = meta_build.existing_launch(self._task.campaign)
        return launch.title if launch is not None else ""

    def _chosen_meta_account(self):
        return next((a for a in self._meta_options.accounts if a.pk == self.meta_account_id), None) \
            if self._meta_options else None

    def _load_meta_options(self):
        account = adops_selectors.account(self.meta_account_id) if self.meta_account_id else None
        self._meta_options = meta_build.build_options(
            self._task.campaign, ad_account=account, page_id=self.meta_page_id
        )

    def get_context_data(self, **kwargs):
        user = self.request.user
        task = self._task
        campaign = task.campaign
        self.task = task
        self.campaign = campaign
        self.creatives = list(campaign.creatives.select_related("project", "area").order_by("pk"))
        self.earlier = list(selectors.earlier_tasks(task))
        brief = selectors.brief_of(task)
        can_assign = user.has_perm(ASSIGN)
        may_decide = services.may_decide(user, task)
        can_deploy = task.awaiting_deployment and may_decide
        can_relaunch = task.is_open and task.is_relaunch and may_decide
        # FR-6.11: the healthy accounts, least loaded first; the first is suggested.
        accounts = selectors.account_choices(campaign.channel) if can_deploy or can_relaunch else []
        chosen_account = self.ad_account or (str(accounts[0]["pk"]) if accounts else "")
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "brief_id": brief.brief_id if brief else "",
                "brief_json": json.dumps(briefs.ordered(brief.content), indent=2, ensure_ascii=False)
                if brief else "",
                "brief_url": reverse("review_brief", args=[task.pk]) if brief else "",
                "can_assign": can_assign and task.is_open,
                "reviewers": list(selectors.reviewers()) if can_assign and task.is_open else [],
                "can_take": task.is_open and task.assigned_to_id is None,
                "can_decide": task.is_open and may_decide and not task.is_relaunch,
                "assigned_elsewhere": task.is_open and not may_decide,
                "can_deploy": can_deploy,
                "can_relaunch": can_relaunch,
                "accounts": accounts,
                "chosen_account": chosen_account,
                # FR-6.12: a pool's relaunch moves every member's ad set.
                "pool_members": list(selectors.pool_members(task.pool_id)) if task.pool_id else [],
                # ROADMAP Q30: the campaign the buyer created, internal only.
                "platform_campaign": getattr(campaign, "platform_campaign", None),
                # ROADMAP Q2: what the buyer sets on the network.
                "platform_budget": f"${campaign.platform_budget_usd:,.2f}" if campaign.budget_usd else "",
                # FR-7.1: a dark-page request for one project joins a pool or opens one.
                "poolable": campaign.poolable,
                "pools": selectors.pool_choices(campaign) if task.awaiting_deployment and campaign.poolable else [],
                "is_meta": campaign.channel == "meta",
                "is_resent": task.kind == Kind.CAMPAIGN_RESENT,
                "rejected": task.status == TaskStatus.REJECTED,
                "audience": campaign.audience,
                "account": campaign.connected_account if campaign.destination == "own_account" else None,
                **self._meta_context(can_deploy),
            }
        )
        return context

    def _meta_context(self, can_deploy):
        if not (can_deploy and client_for(self._task.campaign.channel).builds_on_network):
            return {"can_build": False}
        campaign = self._task.campaign
        options = self._meta_options
        launch = meta_build.existing_launch(campaign)
        return {
            "can_build": True,
            "meta_launch": launch,
            "meta_failed": launch is not None and launch.status == launch.Status.BUILD_FAILED,
            # Fixed once a build started (ad_channels.build._claim); Discard frees it.
            "meta_title_locked": launch is not None and bool(launch.title),
            "meta_title": launch.title if launch is not None and launch.title else self.meta_title,
            "meta_title_max": meta_build.MetaLaunch.TITLE_MAX,
            "meta_name": launch.meta_name if launch is not None else "",
            "meta_accounts": [(a.pk, f"{a.code} · {a.name or a.external_id} ({a.external_id})")
                              for a in options.accounts] if options else [],
            "meta_pages": [(p.id, p.name) for p in options.pages] if options else [],
            "meta_forms": [(f.id, f.name) for f in options.forms] if options else [],
            "meta_problems": [str(p) for p in options.problems] if options else [],
            "meta_ready": bool(self.meta_account_id and self.meta_page_id and self.meta_form_id)
            and not self.building,
            "meta_creatives": [
                (c.pk, c.title, c.get_asset_type_display(), c.pk in self.creative_ids)
                for c in campaign.creatives.order_by("pk")
            ],
        }

    def _run(self, action, success, **kwargs):
        self.notice, self.error, self.field_errors = "", "", {}
        try:
            action(actor=self.request.user, task_id=self.task_id, **kwargs)
        except ValidationError as error:
            messages = _messages(error)
            if isinstance(messages, dict):
                self.field_errors = messages
            else:
                self.error = messages
            return False
        except PermissionDenied:
            self.error = _("This task is assigned to someone else. Ask the lead to reassign it.")
            return False
        finally:
            self._load()
        self.notice = success
        return True

    @live.permission_required(ASSIGN)
    @live.event_handler()
    def assign(self, value: str = "", **kwargs):
        assignee = int(value) if str(value).isdigit() else None
        self._run(services.assign, _("Assignment saved."), assignee_id=assignee)

    @live.permission_required(REVIEW)
    @live.event_handler()
    def take(self, **kwargs):
        self._run(services.take, _("The task is yours. Decide it before the time runs out."))

    @live.permission_required(REVIEW)
    @live.event_handler()
    def approve(self, **kwargs):
        if self._run(services.approve, _("Approved. The brief is ready; create the campaign and record it here.")):
            self._resume_meta_build()

    @live.permission_required(REVIEW)
    @live.event_handler()
    def reject(self, reasons: str = "", **kwargs):
        self.reasons = str(reasons)[: services.REASONS_LENGTH + 100]
        if self._run(services.reject, _("Sent back to the broker with your reasons."), reasons=self.reasons):
            self.reasons = ""

    @live.permission_required(REVIEW)
    @live.event_handler()
    def create_campaign(
        self,
        external_id: str = "",
        ad_account: str = "",
        network_campaign_id: str = "",
        pool: str = "",
        **kwargs,
    ):
        self.external_id = str(external_id)[:40]
        self.ad_account = str(ad_account)[:12]
        self.network_campaign_id = str(network_campaign_id)[:40]
        self.pool = str(pool)[:12]
        self._run(
            services.create_campaign,
            _("Campaign recorded. The broker's request is Live."),
            external_id=self.external_id,
            ad_account=self.ad_account,
            network_campaign_id=self.network_campaign_id,
            pool=self.pool,
        )


    @live.permission_required(REVIEW)
    @live.event_handler()
    def choose_meta_account(self, value: str = "", **kwargs):
        self.meta_account_id = int(value) if str(value).isdigit() else None
        self.meta_page_id, self.meta_form_id, self.meta_error = "", "", ""
        if self._meta_build_offered():
            self._load_meta_options()

    @live.permission_required(REVIEW)
    @live.event_handler()
    def choose_meta_page(self, value: str = "", **kwargs):
        self.meta_page_id, self.meta_form_id, self.meta_error = str(value)[:64], "", ""
        if self._meta_build_offered():
            self._load_meta_options()

    @live.permission_required(REVIEW)
    @live.event_handler()
    def choose_meta_form(self, value: str = "", **kwargs):
        self.meta_form_id = str(value)[:64]

    @live.permission_required(REVIEW)
    @live.event_handler()
    def build_on_meta(self, **kwargs):
        if self.building or not self._meta_build_offered():
            return
        if "budget_usd" in kwargs:
            self._take_form(kwargs)
        self.notice, self.error, self.meta_error, self.field_errors = "", "", "", {}
        self._settings = self._parsed_settings()
        if self._settings is None:
            self.meta_error = _("Check the budget, dates and creatives.")
            return
        account = self._chosen_meta_account()
        if account is None or not (self.meta_page_id and self.meta_form_id):
            self.meta_error = _("Choose the ad account, the Facebook page and the lead form.")
            return
        self._meta_account = account
        self.building = True
        self.start_async(self._build_on_meta, name="build_on_meta")

    def _build_on_meta(self):
        """Runs after the click, while the page shows "Building"; it re-renders when this returns."""
        with translation.override(self._language_for_render()):
            try:
                services.build_on_network(
                    actor=self.request.user, task_id=self.task_id, ad_account=self._meta_account,
                    page_id=self.meta_page_id, lead_form_id=self.meta_form_id, settings=self._settings,
                )
                self.notice = _("Built on Meta and switched on. The broker's request is Live.")
            except ValidationError as error:
                self.meta_error = " ".join(error.messages)
            except PermissionDenied:
                self.meta_error = _("This task is assigned to someone else. Ask the lead to reassign it.")
            finally:
                self.building = False
                self._load()

    @live.permission_required(REVIEW)
    @live.event_handler()
    def discard_meta_build(self, **kwargs):
        if self._run(services.discard_network_build, _("The build was deleted from Meta. Start again when ready.")):
            self.meta_account_id, self.meta_page_id, self.meta_form_id = None, "", ""
            self._resume_meta_build()

    @live.permission_required(REVIEW)
    @live.event_handler()
    def relaunch(self, external_id: str = "", ad_account: str = "", network_campaign_id: str = "", **kwargs):
        self.external_id = str(external_id)[:40]
        self.ad_account = str(ad_account)[:12]
        self.network_campaign_id = str(network_campaign_id)[:40]
        self._run(
            services.relaunch,
            _("Relaunch recorded. Leads that waited go to the campaign now."),
            external_id=self.external_id,
            ad_account=self.ad_account,
            network_campaign_id=self.network_campaign_id,
        )


class BriefDownloadView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """The brief as a JSON file, for the AI execution agent (FR-6.2)."""

    # Signed out: to sign-in. Signed in without the capability: 403.
    permission_required = [BACK_OFFICE, REVIEW]

    def get(self, request, pk):
        task = selectors.task(pk)
        brief = selectors.brief_of(task) if task else None
        if brief is None:
            raise Http404
        response = JsonResponse(
            briefs.ordered(brief.content), json_dumps_params={"indent": 2, "ensure_ascii": False}
        )
        response["Content-Disposition"] = f'attachment; filename="{brief.brief_id}.json"'
        return response
