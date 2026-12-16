"""Campaign admin screens for staff (ROADMAP M3).

Connected accounts: brokers add their own Instagram, Facebook and Google
accounts by hand until the Meta and Google sign-in exists, and staff who
manage ad accounts check them here (SRS §2.2; ROADMAP Q11).

Campaigns: what media buyers created on Meta and Google from brokers'
requests (ROADMAP Q30). Read only; they are recorded from the review task
page. Internal: they show the ad spend cap and the ad account.

Pools: dark-page requests that share one Meta ad set (FR-7.1, FR-7.3). They
are opened from the review task page; here Platform Admin and the Media
Buying Lead (``manage_live_campaigns``) pause, resume or end one on Meta
with every member request (``services.switch_pool``).

Campaigns on the networks: read only, recorded from the review task page.
Platform Admin and the Media Buying Lead (``manage_live_campaigns``) pause,
resume or end one on Meta from its page or the list
(``services.switch_delivery``, owner 2026-12-16); ending asks first.

Relaunches: campaigns and pools moved to a healthy ad account after theirs
was disabled (FR-6.12, ROADMAP M9). Read only; recorded from relaunch tasks.
"""

from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.http import Http404, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from unfold.admin import ModelAdmin
from unfold.decorators import action

from . import selectors, services
from .models import TRANSITIONS, AccountStatus, CampaignPool, ConnectedAccount, PlatformCampaign, Relaunch


@admin.register(ConnectedAccount)
class ConnectedAccountAdmin(ModelAdmin):
    list_display = ["handle", "platform", "office", "status", "created_at"]
    list_filter = ["status", "platform"]
    search_fields = ["handle", "office__company_name"]
    list_select_related = ["office"]
    readonly_fields = ["office", "platform", "handle", "added_by", "verified_at", "created_at"]
    fields = ["office", "platform", "handle", "status", "external_id", "added_by", "verified_at", "created_at"]
    actions = ["mark_verified"]

    def has_add_permission(self, request):
        return False  # brokers add them on their Pages page

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description=_("Mark as verified"), permissions=["change"])
    def mark_verified(self, request, queryset):
        changed = queryset.exclude(status=AccountStatus.VERIFIED).update(
            status=AccountStatus.VERIFIED, verified_at=timezone.now()
        )
        self.message_user(
            request,
            ngettext("%(count)d account marked as verified.", "%(count)d accounts marked as verified.", changed)
            % {"count": changed},
        )

    def save_model(self, request, obj, form, change):
        if "status" in form.changed_data and obj.status == AccountStatus.VERIFIED:
            obj.verified_at = timezone.now()
        super().save_model(request, obj, form, change)


def _confirm_page(model_admin, request, texts, lines, hidden):
    """The page that asks before a network switch. Every detail button asks, so a link alone changes nothing."""
    question, consequence, submit, variant = texts
    context = {
        **model_admin.admin_site.each_context(request),
        "title": question,
        "question": question,
        "consequence": consequence,
        "submit_label": submit,
        "variant": variant,
        "lines": lines,
        "hidden": hidden,
        "opts": model_admin.model._meta,
        "media": model_admin.media,
    }
    return TemplateResponse(
        request, "admin/campaigns/platformcampaign/switch_confirmation.html", context, using="django"
    )


@admin.register(PlatformCampaign)
class PlatformCampaignAdmin(ModelAdmin):
    list_display = [
        "external_id", "request", "office", "request_status", "channel", "ad_account", "pool", "halted",
        "budget_cap_usd", "created_by", "created_at",
    ]
    list_filter = ["channel", "budget_kind", ("halted_at", admin.EmptyFieldListFilter)]
    search_fields = [
        "external_id", "network_campaign_id", "ad_account__external_id", "request__office__company_name",
    ]
    list_select_related = ["request__office", "request__project", "created_by", "pool", "ad_account"]
    fields = [
        "request", "request_status", "channel", "external_id", "network_campaign_id", "ad_account", "pool",
        "budget_kind", "budget_cap_usd", "halted_at", "created_by", "created_at",
    ]
    readonly_fields = fields
    actions = ["pause_campaigns", "resume_campaigns", "end_campaigns"]
    actions_detail = ["pause_campaign", "resume_campaign", "end_campaign"]

    @admin.display(description=_("request status"), ordering="request__status")
    def request_status(self, obj):
        return obj.request.get_status_display()

    @admin.display(description=_("broker office"), ordering="request__office__company_name")
    def office(self, obj):
        return obj.request.office

    @admin.display(description=_("halted"), boolean=True, ordering="halted_at")
    def halted(self, obj):
        """FR-6.12: its ad account was disabled and it waits for a relaunch."""
        return obj.is_halted

    def has_add_permission(self, request):
        return False  # recorded from the review task page

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    # Pause, resume and end on the network (services.switch_delivery). The
    # service checks the capability again: hiding a button is only convenience.

    def _may_switch(self, request, object_id, move):
        if not request.user.has_perm(services.MANAGE_LIVE_CAMPAIGNS):
            return False
        if object_id is None:
            return True
        record = self.get_object(request, object_id)
        return (
            record is not None and not record.pool_id and not record.is_halted
            and record.request.status in TRANSITIONS[move][0]
        )

    def has_pause_live_permission(self, request, object_id=None):
        return self._may_switch(request, object_id, "pause")

    def has_resume_live_permission(self, request, object_id=None):
        return self._may_switch(request, object_id, "unpause")

    def has_end_live_permission(self, request, object_id=None):
        return self._may_switch(request, object_id, "end")

    def _switch(self, request, records, change, done):
        switched = 0
        for record in records:
            try:
                services.switch_delivery(actor=request.user, platform_campaign_id=record.pk, change=change)
            except (ValidationError, PermissionDenied) as error:
                text = " ".join(getattr(error, "messages", [])) or _("You may not change this campaign.")
                self.message_user(request, f"{record}: {text}", messages.WARNING)
            else:
                switched += 1
        if switched:
            self.message_user(request, done(switched), messages.SUCCESS)
        return switched

    def _confirm(self, request, records, change, *, hidden):
        """The page that asks before a switch. Every detail button asks, so a link alone changes nothing."""
        texts = {
            "pause": (
                _("Pause these campaigns on the network?"),
                _("They stop delivering and their requests become Paused. Resume them at any time."),
                _("Yes, pause"), "primary",
            ),
            "resume": (
                _("Resume these campaigns on the network?"),
                _("They deliver again and their requests become Live."),
                _("Yes, resume"), "primary",
            ),
            "end": (
                _("End these campaigns on the network?"),
                _(
                    "They stop for good (archived on Meta) and their requests become Ended. "
                    "Leads that still arrive keep reaching the offices. This can't be undone."
                ),
                _("Yes, end them"), "danger",
            ),
        }
        lines = [f"{record.request} · {record.external_id} — {record.request.get_status_display()}"
                 for record in records]
        return _confirm_page(self, request, texts[change], lines, hidden)

    @staticmethod
    def _paused(count):
        return ngettext("%(count)d campaign paused on the network.",
                        "%(count)d campaigns paused on the network.", count) % {"count": count}

    @staticmethod
    def _resumed(count):
        return ngettext("%(count)d campaign resumed on the network.",
                        "%(count)d campaigns resumed on the network.", count) % {"count": count}

    @staticmethod
    def _ended(count):
        return ngettext("%(count)d campaign ended on the network.",
                        "%(count)d campaigns ended on the network.", count) % {"count": count}

    @admin.action(description=_("Pause on the network"), permissions=["pause_live"])
    def pause_campaigns(self, request, queryset):
        self._switch(request, queryset, "pause", self._paused)

    @admin.action(description=_("Resume on the network"), permissions=["resume_live"])
    def resume_campaigns(self, request, queryset):
        self._switch(request, queryset, "resume", self._resumed)

    @admin.action(description=_("End on the network"), permissions=["end_live"])
    def end_campaigns(self, request, queryset):
        if request.POST.get("post") != "yes":
            hidden = [("action", "end_campaigns"), ("post", "yes")]
            hidden += [(helpers.ACTION_CHECKBOX_NAME, str(record.pk)) for record in queryset]
            return self._confirm(request, list(queryset), "end", hidden=hidden)
        self._switch(request, queryset, "end", self._ended)
        return None

    def _detail_switch(self, request, object_id, change, done):
        """A detail button: GET asks (``_confirm``), POST switches and goes back to the page."""
        record = self.get_object(request, object_id)
        if record is None:
            raise Http404
        if request.method != "POST" or request.POST.get("post") != "yes":
            return self._confirm(request, [record], change, hidden=[("post", "yes")])
        self._switch(request, [record], change, done)
        return HttpResponseRedirect(reverse("admin:campaigns_platformcampaign_change", args=[record.pk]))

    @action(description=_("Pause on the network"), permissions=["pause_live"], icon="pause_circle")
    def pause_campaign(self, request, object_id):
        return self._detail_switch(request, object_id, "pause", self._paused)

    @action(description=_("Resume on the network"), permissions=["resume_live"], icon="play_circle")
    def resume_campaign(self, request, object_id):
        return self._detail_switch(request, object_id, "resume", self._resumed)

    @action(description=_("End on the network"), permissions=["end_live"], icon="stop_circle")
    def end_campaign(self, request, object_id):
        return self._detail_switch(request, object_id, "end", self._ended)


class PoolMemberInline(admin.TabularInline):
    model = PlatformCampaign
    fk_name = "pool"
    extra = 0
    fields = ["request", "office", "daily_budget", "status", "created_at"]
    readonly_fields = fields
    can_delete = False
    verbose_name = _("member")
    verbose_name_plural = _("members")

    @admin.display(description=_("broker office"))
    def office(self, obj):
        return obj.request.office

    @admin.display(description=_("daily budget (USD)"))
    def daily_budget(self, obj):
        return obj.request.daily_budget_usd

    @admin.display(description=_("status"))
    def status(self, obj):
        return obj.request.get_status_display()

    def has_add_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("request__office")


@admin.register(CampaignPool)
class CampaignPoolAdmin(ModelAdmin):
    list_display = [
        "__str__", "target", "audience", "creative", "ad_account", "members", "daily_budget", "status",
        "halted_at", "created_at",
    ]
    list_filter = ["status", ("halted_at", admin.EmptyFieldListFilter), ("project", admin.EmptyFieldListFilter)]
    search_fields = [
        "external_id", "ad_account__external_id", "project__name_en", "project__name_ar",
        "area__name_en", "area__name_ar",
    ]
    list_select_related = ["project", "developer", "area", "unit_type", "audience", "creative", "ad_account"]
    fields = [
        "channel", "external_id", "ad_account", "project", "developer", "area", "unit_type", "audience",
        "creative", "status", "halted_at", "created_by", "created_at",
    ]
    readonly_fields = fields
    inlines = [PoolMemberInline]
    # Owner, 2026-12-16: a pool switch reaches Meta and every member request.
    actions = ["pause_pools", "resume_pools", "end_pools"]
    actions_detail = ["pause_pool", "resume_pool", "end_pool"]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(member_count=Count("members"))

    @admin.display(description=_("members"), ordering="member_count")
    def members(self, obj):
        return obj.member_count

    @admin.display(description=_("target"))
    def target(self, obj):
        """The project, or a general pool's area, developer and unit type (ROADMAP Q21a)."""
        return obj.target_label

    @admin.display(description=_("combined daily budget (USD)"))
    def daily_budget(self, obj):
        """FR-7.3: the members' daily budgets added up (the draw's B_total)."""
        budgets = [record.request.daily_budget_usd for record in selectors.pool_members(obj.pk)]
        return sum((budget for budget in budgets if budget), start=0)

    def has_add_permission(self, request):
        return False  # opened from the review task page

    def has_delete_permission(self, request, obj=None):
        return False

    def _may_switch(self, request, object_id, change):
        if not request.user.has_perm(services.MANAGE_LIVE_CAMPAIGNS):
            return False
        if object_id is None:
            return True
        pool = self.get_object(request, object_id)
        return pool is not None and not pool.is_halted and pool.status in services.POOL_SWITCHES[change][0]

    def has_pause_pool_permission(self, request, object_id=None):
        return self._may_switch(request, object_id, "pause")

    def has_resume_pool_permission(self, request, object_id=None):
        return self._may_switch(request, object_id, "resume")

    def has_end_pool_permission(self, request, object_id=None):
        return self._may_switch(request, object_id, "end")

    def _switch(self, request, pools, change, done):
        switched = 0
        for pool in pools:
            try:
                services.switch_pool(actor=request.user, pool_id=pool.pk, change=change)
            except (ValidationError, PermissionDenied) as error:
                text = " ".join(getattr(error, "messages", [])) or _("You may not change this pool.")
                self.message_user(request, f"{pool}: {text}", messages.WARNING)
            else:
                switched += 1
        if switched:
            self.message_user(request, done(switched), messages.SUCCESS)
        return switched

    def _confirm(self, request, pools, change, *, hidden):
        texts = {
            "pause": (
                _("Pause these pools on the network?"),
                _("Every campaign in them stops delivering, and their Live requests become Paused. "
                  "No new request joins a paused pool. Resume them at any time."),
                _("Yes, pause"), "primary",
            ),
            "resume": (
                _("Resume these pools on the network?"),
                _("Every campaign in them delivers again, and their Paused requests become Live."),
                _("Yes, resume"), "primary",
            ),
            "end": (
                _("End these pools on the network?"),
                _(
                    "Every campaign in them stops for good (archived on Meta) and their requests become "
                    "Ended. Leads that still arrive keep reaching the offices. This can't be undone."
                ),
                _("Yes, end them"), "danger",
            ),
        }
        lines = []
        for pool in pools:
            lines.append(f"{pool} · {pool.external_id} — {pool.get_status_display()}")
            lines += [f"    {record.request} — {record.request.get_status_display()}"
                      for record in selectors.pool_members(pool.pk)]
        return _confirm_page(self, request, texts[change], lines, hidden)

    @staticmethod
    def _paused(count):
        return ngettext("%(count)d pool paused on the network, with its campaigns.",
                        "%(count)d pools paused on the network, with their campaigns.", count) % {"count": count}

    @staticmethod
    def _resumed(count):
        return ngettext("%(count)d pool resumed on the network, with its campaigns.",
                        "%(count)d pools resumed on the network, with their campaigns.", count) % {"count": count}

    @staticmethod
    def _ended(count):
        return ngettext("%(count)d pool ended on the network, with its campaigns.",
                        "%(count)d pools ended on the network, with their campaigns.", count) % {"count": count}

    def _list_switch(self, request, queryset, change, action_name, done):
        """Every list action asks first: a pool switch reaches several offices' campaigns."""
        if request.POST.get("post") != "yes":
            hidden = [("action", action_name), ("post", "yes")]
            hidden += [(helpers.ACTION_CHECKBOX_NAME, str(pool.pk)) for pool in queryset]
            return self._confirm(request, list(queryset), change, hidden=hidden)
        self._switch(request, queryset, change, done)
        return None

    @admin.action(description=_("Pause pools on the network"), permissions=["pause_pool"])
    def pause_pools(self, request, queryset):
        return self._list_switch(request, queryset, "pause", "pause_pools", self._paused)

    @admin.action(description=_("Resume pools on the network"), permissions=["resume_pool"])
    def resume_pools(self, request, queryset):
        return self._list_switch(request, queryset, "resume", "resume_pools", self._resumed)

    @admin.action(description=_("End pools on the network"), permissions=["end_pool"])
    def end_pools(self, request, queryset):
        return self._list_switch(request, queryset, "end", "end_pools", self._ended)

    def _detail_switch(self, request, object_id, change, done):
        """A detail button: GET asks (``_confirm``), POST switches and goes back to the page."""
        pool = self.get_object(request, object_id)
        if pool is None:
            raise Http404
        if request.method != "POST" or request.POST.get("post") != "yes":
            return self._confirm(request, [pool], change, hidden=[("post", "yes")])
        self._switch(request, [pool], change, done)
        return HttpResponseRedirect(reverse("admin:campaigns_campaignpool_change", args=[pool.pk]))

    @action(description=_("Pause pool on the network"), permissions=["pause_pool"], icon="pause_circle")
    def pause_pool(self, request, object_id):
        return self._detail_switch(request, object_id, "pause", self._paused)

    @action(description=_("Resume pool on the network"), permissions=["resume_pool"], icon="play_circle")
    def resume_pool(self, request, object_id):
        return self._detail_switch(request, object_id, "resume", self._resumed)

    @action(description=_("End pool on the network"), permissions=["end_pool"], icon="stop_circle")
    def end_pool(self, request, object_id):
        return self._detail_switch(request, object_id, "end", self._ended)


@admin.register(Relaunch)
class RelaunchAdmin(ModelAdmin):
    """FR-6.12: what moved where after an ad account was disabled. Never changed."""

    list_display = [
        "relaunched_at", "platform_campaign", "pool", "old_external_id", "old_ad_account",
        "new_external_id", "new_ad_account", "relaunched_by",
    ]
    list_filter = ["channel"]
    search_fields = ["old_external_id", "new_external_id"]
    list_select_related = ["platform_campaign__request", "pool", "old_ad_account", "new_ad_account", "relaunched_by"]
    fields = [
        "platform_campaign", "pool", "channel", "old_external_id", "old_network_campaign_id", "old_ad_account",
        "new_external_id", "new_network_campaign_id", "new_ad_account", "relaunched_by", "relaunched_at",
    ]
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
