"""The platform's ad accounts in the admin (SRS §4.2, FR-6.10 to FR-6.12; ROADMAP M9).

Staff with ``manage_master_data`` add Business Managers and ad accounts,
and mark an account disabled when Meta disables it, or healthy again when
Meta reinstates it (ROADMAP Q24). Marking it disabled halts its campaigns
and opens their relaunch tasks (``adops.services``), so it asks for
confirmation and a reason first. Accounts are never deleted: campaigns keep
pointing at the account they ran on.

The list warns when the Meta accounts fall below FR-6.11's minimum.
"""

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.template.response import TemplateResponse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.utils.translation import ngettext
from unfold.admin import ModelAdmin, TabularInline
from unfold.widgets import UnfoldAdminTextareaWidget

from campaigns import selectors as campaign_selectors

from . import selectors, services
from .models import AdAccount, BusinessManager, Health, HealthChange


class ReasonForm(forms.Form):
    reason = forms.CharField(
        label=gettext_lazy("Reason"),
        required=False,
        max_length=services.REASON_LENGTH,
        widget=UnfoldAdminTextareaWidget(attrs={"rows": 3}),
        help_text=gettext_lazy("For example what Meta's notice said. Kept in the account's history."),
    )


@admin.register(BusinessManager)
class BusinessManagerAdmin(ModelAdmin):
    list_display = ["name", "external_id", "token", "accounts", "healthy_accounts", "created_at"]
    search_fields = ["name", "external_id"]
    # US-META-01: the token is only ever shown masked.
    fields = ["name", "external_id", "token", "token_status", "token_checked_at", "token_error", "created_at"]
    readonly_fields = ["token", "token_status", "token_checked_at", "token_error", "created_at"]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            account_count=Count("ad_accounts"),
            healthy_count=Count("ad_accounts", filter=Q(ad_accounts__health=Health.HEALTHY)),
        )

    @admin.display(description=gettext_lazy("ad accounts"), ordering="account_count")
    def accounts(self, obj):
        return obj.account_count

    @admin.display(description=gettext_lazy("healthy"), ordering="healthy_count")
    def healthy_accounts(self, obj):
        return obj.healthy_count

    @admin.display(description=gettext_lazy("token"))
    def token(self, obj):
        return obj.masked_token or "—"

    def has_delete_permission(self, request, obj=None):
        return False


class HealthChangeInline(TabularInline):
    model = HealthChange
    extra = 0
    fields = ["changed_at", "from_health", "to_health", "reason", "changed_by", "campaigns_halted"]
    readonly_fields = fields
    can_delete = False
    verbose_name_plural = gettext_lazy("health history")

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(AdAccount)
class AdAccountAdmin(ModelAdmin):
    list_display = ["code", "external_id", "channel", "business_manager", "health", "running", "health_changed_at"]
    list_display_links = ["code", "external_id"]
    list_filter = ["health", "channel", "business_manager"]
    search_fields = ["external_id", "name", "business_manager__name"]
    list_select_related = ["business_manager"]
    inlines = [HealthChangeInline]
    actions = ["disable_accounts", "restore_accounts"]

    def get_fields(self, request, obj=None):
        return ["code", "channel", "external_id", "name", "currency", "business_manager", "health", "health_changed_at", "created_at"]

    def get_readonly_fields(self, request, obj=None):
        # Health changes only through the actions; the IDs are fixed once campaigns use the account.
        fixed = ["code", "currency", "health", "health_changed_at", "created_at"]
        return fixed + (["channel", "external_id"] if obj is not None else [])

    @admin.display(description=gettext_lazy("code"), ordering="pk")
    def code(self, obj):
        return obj.code

    def get_queryset(self, request):
        return selectors.with_running(super().get_queryset(request))

    @admin.display(description=gettext_lazy("running ad sets"))
    def running(self, obj):
        """FR-6.11: how many running ad sets the account carries (a pool counts once)."""
        return obj.running_singles + obj.running_pools

    def changelist_view(self, request, extra_context=None):
        spread = selectors.spread()
        if spread.below_minimum and request.method == "GET":
            self.message_user(
                request,
                _(
                    "Only %(accounts)d healthy Meta ad accounts across %(managers)d Business Managers. "
                    "Keep at least %(min_accounts)d across %(min_managers)d (FR-6.11)."
                )
                % {
                    "accounts": spread.healthy_accounts,
                    "managers": spread.business_managers,
                    "min_accounts": spread.min_accounts,
                    "min_managers": spread.min_business_managers,
                },
                messages.WARNING,
            )
        return super().changelist_view(request, extra_context)

    def has_delete_permission(self, request, obj=None):
        return False

    def has_manage_permission(self, request):
        """The actions change health and halt campaigns: ``manage_master_data`` (adops.services)."""
        return services.may_manage(request.user)

    def _confirm(self, request, queryset, *, action, question, consequence, nothing, submit, variant, rows):
        form = ReasonForm(request.POST if request.POST.get("post") == "yes" else None)
        context = {
            **self.admin_site.each_context(request),
            "title": question,
            "question": question,
            "consequence": consequence,
            "nothing_to_do": nothing,
            "submit_label": submit,
            "variant": variant,
            "rows": rows,
            "form": form,
            "action": action,
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
            "opts": self.model._meta,
            "media": self.media,
        }
        return TemplateResponse(request, "admin/adops/adaccount/health_confirmation.html", context)

    def _apply(self, request, queryset, change, done_message):
        form = ReasonForm(request.POST)
        reason = form.cleaned_data["reason"] if form.is_valid() else ""
        changed = 0
        for account in queryset:
            try:
                change(request.user, account.pk, reason)
            except (ValidationError, PermissionDenied) as error:
                text = " ".join(getattr(error, "messages", [])) or _("You may not change this account.")
                self.message_user(request, f"{account.code}: {text}", messages.WARNING)
            else:
                changed += 1
        if changed:
            self.message_user(request, done_message(changed))

    @admin.action(description=gettext_lazy("Mark disabled (Meta disabled them)"), permissions=["manage"])
    def disable_accounts(self, request, queryset):
        accounts = list(queryset.filter(health=Health.HEALTHY).order_by("pk"))
        if request.POST.get("post") == "yes":
            self._apply(
                request,
                accounts,
                services.disable_account,
                lambda count: ngettext(
                    "%(count)d account marked disabled. Its campaigns are halted and their relaunch tasks are in the review queue.",
                    "%(count)d accounts marked disabled. Their campaigns are halted and their relaunch tasks are in the review queue.",
                    count,
                )
                % {"count": count},
            )
            return None
        rows = []
        for account in accounts:
            records, pools = campaign_selectors.running_on_account(account.pk)
            rows.append(
                {
                    "account": account,
                    "detail": ngettext(
                        "%(count)d running ad set to relaunch", "%(count)d running ad sets to relaunch",
                        len(records) + len(pools),
                    )
                    % {"count": len(records) + len(pools)},
                }
            )
        return self._confirm(
            request,
            queryset,
            action="disable_accounts",
            question=_("Mark these ad accounts disabled?"),
            consequence=_(
                "Their campaigns are halted at once: new leads wait in staging. A relaunch task, due in four "
                "hours, opens in the review queue for each ad set. Brokers see no change."
            ),
            nothing=_("All the selected accounts are already disabled."),
            submit=_("Yes, mark them disabled"),
            variant="danger",
            rows=rows,
        )

    @admin.action(description=gettext_lazy("Mark healthy again (Meta reinstated them)"), permissions=["manage"])
    def restore_accounts(self, request, queryset):
        accounts = list(queryset.filter(health=Health.DISABLED).order_by("pk"))
        if request.POST.get("post") == "yes":
            self._apply(
                request,
                accounts,
                services.restore_account,
                lambda count: ngettext(
                    "%(count)d account marked healthy.", "%(count)d accounts marked healthy.", count
                )
                % {"count": count},
            )
            return None
        return self._confirm(
            request,
            queryset,
            action="restore_accounts",
            question=_("Mark these ad accounts healthy again?"),
            consequence=_(
                "They can take new campaigns again. Campaigns already being relaunched stay on their tasks."
            ),
            nothing=_("None of the selected accounts is disabled."),
            submit=_("Yes, mark them healthy"),
            variant="primary",
            rows=[{"account": account, "detail": ""} for account in accounts],
        )
