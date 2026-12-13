"""Campaign admin screens for staff (ROADMAP M3).

Connected accounts: brokers add their own Instagram, Facebook and Google
accounts by hand until the Meta and Google sign-in exists, and staff who
manage ad accounts check them here (SRS §2.2; ROADMAP Q11).

Campaigns: what media buyers created on Meta and Google from brokers'
requests (ROADMAP Q30). Read only; they are recorded from the review task
page. Internal: they show the ad spend cap and the ad account.

Pools: dark-page requests that share one Meta ad set (FR-7.1, FR-7.3). They
are opened from the review task page; here the lead or an admin pauses,
reopens or ends one (``services.set_pool_status``).

Relaunches: campaigns and pools moved to a healthy ad account after theirs
was disabled (FR-6.12, ROADMAP M9). Read only; recorded from relaunch tasks.
"""

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from unfold.admin import ModelAdmin

from . import selectors, services
from .models import AccountStatus, CampaignPool, ConnectedAccount, PlatformCampaign, PoolStatus, Relaunch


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


@admin.register(PlatformCampaign)
class PlatformCampaignAdmin(ModelAdmin):
    list_display = [
        "external_id", "request", "office", "channel", "ad_account", "pool", "halted", "budget_cap_usd",
        "created_by", "created_at",
    ]
    list_filter = ["channel", "budget_kind", ("halted_at", admin.EmptyFieldListFilter)]
    search_fields = [
        "external_id", "network_campaign_id", "ad_account__external_id", "request__office__company_name",
    ]
    list_select_related = ["request__office", "request__project", "created_by", "pool", "ad_account"]
    fields = [
        "request", "channel", "external_id", "network_campaign_id", "ad_account", "pool",
        "budget_kind", "budget_cap_usd", "halted_at", "created_by", "created_at",
    ]
    readonly_fields = fields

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
    actions = ["pause_pools", "reopen_pools", "end_pools"]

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

    def _set_status(self, request, queryset, status):
        changed = 0
        for pool in queryset:
            try:
                services.set_pool_status(request.user, pool.pk, status)
            except (ValidationError, PermissionDenied) as error:
                text = " ".join(getattr(error, "messages", [])) or _("You may not change this pool.")
                self.message_user(request, f"{pool}: {text}", messages.WARNING)
            else:
                changed += 1
        if changed:
            self.message_user(
                request,
                ngettext("%(count)d pool changed.", "%(count)d pools changed.", changed) % {"count": changed},
            )

    @admin.action(description=_("Pause the selected pools"), permissions=["change"])
    def pause_pools(self, request, queryset):
        self._set_status(request, queryset, PoolStatus.PAUSED)

    @admin.action(description=_("Reopen the selected pools"), permissions=["change"])
    def reopen_pools(self, request, queryset):
        self._set_status(request, queryset, PoolStatus.ACTIVE)

    @admin.action(description=_("End the selected pools (no new members)"), permissions=["change"])
    def end_pools(self, request, queryset):
        self._set_status(request, queryset, PoolStatus.TERMINATED)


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
