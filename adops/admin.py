"""The platform's ad accounts in the admin (SRS §4.2, FR-6.10 to FR-6.12; ROADMAP M9).

Staff with ``manage_master_data`` add Business Managers and ad accounts,
and mark an account disabled when Meta disables it, or healthy again when
Meta reinstates it (ROADMAP Q24). Marking it disabled halts its campaigns
and opens their relaunch tasks (``adops.services``), so it asks for
confirmation and a reason first. Accounts are never deleted: campaigns keep
pointing at the account they ran on.

The list warns when the Meta accounts fall below FR-6.11's minimum.

US-META-01: a Business Manager is connected with Facebook Login for
Business ("Connect with Facebook" on the list, "Reconnect with Facebook" on
its page). The server trades the login code for a system-user token, so
nobody copies a token; it is stored encrypted and shown only masked. The
Meta calls are in ``ad_channels.meta_ads.sync``.
"""

import secrets
from urllib.parse import urlencode, urlsplit

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import translation
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.views.decorators.debug import sensitive_variables
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.utils.translation import ngettext
from unfold.admin import ModelAdmin, TabularInline
from unfold.decorators import action
from unfold.widgets import UnfoldAdminTextareaWidget

from ad_channels.meta_ads import sync as meta_sync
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


# Session key for one Facebook Login round trip: the CSRF state, the
# Business Manager being reconnected (or None) and the admin's language.
CONNECT_SESSION_KEY = "meta_connect"


@admin.register(BusinessManager)
class BusinessManagerAdmin(ModelAdmin):
    list_display = ["name", "external_id", "token", "accounts", "healthy_accounts", "created_at"]
    search_fields = ["name", "external_id"]
    # US-META-01: the token is only ever shown masked.
    fields = ["name", "external_id", "token", "token_status", "token_checked_at", "token_error", "created_at"]
    readonly_fields = ["token", "token_status", "token_checked_at", "token_error", "created_at"]
    actions = ["recheck_tokens"]
    actions_list = ["connect_with_facebook"]
    actions_detail = ["reconnect_with_facebook"]

    # Facebook Login for Business (US-META-01, FR-6.10).

    def get_urls(self):
        view = self.admin_site.admin_view
        info = self.opts.app_label, self.opts.model_name
        return [
            path("connect/", view(self.connect_view), name="%s_%s_connect" % info),
            path("connect/callback/", view(self.callback_view), name="%s_%s_connect_callback" % info),
            *super().get_urls(),
        ]

    @staticmethod
    def login_configured():
        return bool(settings.META_APP_ID and settings.META_LOGIN_CONFIG_ID)

    def _url(self, name, *args, lang=None):
        info = self.opts.app_label, self.opts.model_name
        with translation.override(lang or translation.get_language()):
            return reverse(f"admin:{info[0]}_{info[1]}_{name}", args=args)

    def _callback_uri(self, request):
        # Meta matches redirect_uri exactly, so it is the same whatever the
        # admin's language: register only the /en/ one in the Meta app.
        if settings.META_LOGIN_REDIRECT_URI:  # Behind a proxy the request looks like http.
            return settings.META_LOGIN_REDIRECT_URI
        return request.build_absolute_uri(self._url("connect_callback", lang="en"))

    def _target(self, request, pk):
        """The Business Manager being reconnected (or None), with the permission checked."""
        if pk is None:
            if not self.has_add_permission(request):
                raise PermissionDenied
            return None
        try:
            bm = get_object_or_404(BusinessManager, pk=int(pk))
        except (TypeError, ValueError):
            raise Http404 from None
        if not self.has_change_permission(request, bm):
            raise PermissionDenied
        return bm

    def connect_view(self, request):
        bm = self._target(request, request.GET.get("bm"))
        back = self._url("change", bm.pk) if bm else self._url("changelist")
        if not self.login_configured():
            self.message_user(
                request,
                _("Facebook Login isn't set up: set META_APP_ID and META_LOGIN_CONFIG_ID."),
                messages.ERROR,
            )
            return HttpResponseRedirect(back)
        callback = urlsplit(self._callback_uri(request))
        if callback.netloc and callback.netloc != request.get_host():
            # Facebook returns to the callback's address, and the browser's
            # sign-in cookie belongs to the address the admin is open on: start
            # there, or the callback finds no session.
            there = f"{callback.scheme}://{callback.netloc}{back}"
            self.message_user(
                request,
                format_html(
                    _("Facebook sends you back to {address}, so connect from there: open {link}, sign in, "
                      "and press Connect with Facebook again."),
                    address=callback.netloc,
                    link=format_html('<a href="{}" class="underline">{}</a>', there, there),
                ),
                messages.WARNING,
            )
            return HttpResponseRedirect(back)
        state = secrets.token_urlsafe(32)
        request.session[CONNECT_SESSION_KEY] = {
            "state": state,
            "bm": bm.pk if bm else None,
            "lang": translation.get_language(),
        }
        query = urlencode(
            {
                "client_id": settings.META_APP_ID,
                "redirect_uri": self._callback_uri(request),
                "state": state,
                "config_id": settings.META_LOGIN_CONFIG_ID,
                "response_type": "code",
                "override_default_response_type": "true",
            }
        )
        return HttpResponseRedirect(f"https://www.facebook.com/{settings.META_API_VERSION}/dialog/oauth?{query}")

    @method_decorator(sensitive_variables("code"))
    def callback_view(self, request):
        pending = request.session.pop(CONNECT_SESSION_KEY, None)  # Single use.
        state = request.GET.get("state", "")
        if not pending or not state or not secrets.compare_digest(state, pending["state"]):
            # Never exchange a code this browser session didn't ask for.
            self.message_user(
                request,
                _("This Facebook login wasn't started from this browser session, or it was already used. "
                  "Nothing was changed: start again with Connect with Facebook."),
                messages.ERROR,
            )
            return HttpResponseRedirect(self._url("changelist"))
        # The callback always arrives on /en/ (one registered URL), so answer
        # in the language the admin started in.
        with translation.override(pending.get("lang") or translation.get_language()):
            return self._finish_connect(request, pending)

    @method_decorator(sensitive_variables("code"))
    def _finish_connect(self, request, pending):
        bm = self._target(request, pending["bm"])
        lang = translation.get_language()
        back = self._url("change", bm.pk, lang=lang) if bm else self._url("changelist", lang=lang)
        code = request.GET.get("code", "")
        if request.GET.get("error") or not code:
            self.message_user(request, _("Facebook login was cancelled. Nothing was changed."), messages.WARNING)
            return HttpResponseRedirect(back)
        try:
            connected, created = meta_sync.connect_business(
                code,
                self._callback_uri(request),
                expected=bm,
                may_replace=lambda existing: self.has_change_permission(request, existing),
            )
        except meta_sync.ConnectError as error:
            self.message_user(request, str(error), messages.ERROR)
            return HttpResponseRedirect(back)
        if created:
            self.log_addition(request, connected, [{"added": {}}])
        else:
            self.log_change(request, connected, [{"changed": {"fields": ["token"]}}])
        try:
            loaded = meta_sync.load_ad_accounts(connected)
        except meta_sync.SyncError as error:
            self.message_user(
                request,
                _("Connected %(bm)s, but its ad accounts couldn't be loaded: %(reason)s. Reconnect to try again.")
                % {"bm": connected, "reason": str(error).rstrip(".")},
                messages.WARNING,
            )
        else:
            self.message_user(
                request,
                _("Connected %(bm)s: %(created)d ad accounts added, %(updated)d updated.")
                % {"bm": connected, "created": loaded.created, "updated": loaded.updated},
                messages.SUCCESS,
            )
        return HttpResponseRedirect(self._url("change", connected.pk, lang=lang))

    # The buttons show even before Facebook Login is set up; connect_view
    # then explains which settings are missing.
    def has_connect_permission(self, request):
        return self.has_add_permission(request)

    def has_reconnect_permission(self, request, object_id):
        bm = self.get_object(request, object_id)
        return bm is not None and self.has_change_permission(request, bm)

    @action(description=gettext_lazy("Connect with Facebook"), permissions=["connect"], icon="add_link")
    def connect_with_facebook(self, request):
        return HttpResponseRedirect(self._url("connect"))

    @action(description=gettext_lazy("Reconnect with Facebook"), permissions=["reconnect"], icon="sync_lock")
    def reconnect_with_facebook(self, request, object_id):
        bm = self.get_object(request, object_id)
        if bm is None:
            raise Http404
        return HttpResponseRedirect(f"{self._url('connect')}?{urlencode({'bm': bm.pk})}")

    @admin.action(description=gettext_lazy("Recheck token with Meta"), permissions=["change"])
    def recheck_tokens(self, request, queryset):
        for bm in queryset:
            meta_sync.recheck_token(bm)
            if not bm.token_ciphertext:
                continue
            level = messages.SUCCESS if bm.has_valid_token else messages.WARNING
            text = _("%(bm)s: token is %(status)s.") % {"bm": bm, "status": bm.get_token_status_display()}
            if bm.token_error:
                text = f"{text} {bm.token_error}"
            self.message_user(request, text, level)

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


class AliveManagerFilter(admin.RelatedFieldListFilter):
    """Filter by Business Manager, offering only those not deleted."""

    def field_choices(self, field, request, model_admin):
        return [(bm.pk, str(bm)) for bm in BusinessManager.objects.alive()]


class AdAccountForm(forms.ModelForm):
    """A new Meta ad account under a connected Business Manager is checked on Meta (US-META-01).

    A manager typed in by hand (never connected) keeps master's manual flow:
    nothing is asked of Meta.

    Meta gives its name (unless staff typed one) and its billing currency,
    which the launch needs (US-META-02).
    """

    def clean(self):
        cleaned = super().clean()
        manager = cleaned.get("business_manager")
        if (
            self.instance.pk is None
            and cleaned.get("channel") == "meta"
            and cleaned.get("external_id")
            and manager is not None
            and manager.token_ciphertext
            and not self.errors
        ):
            try:
                info = meta_sync.describe_ad_account(manager, cleaned["external_id"])
            except meta_sync.SyncError as error:
                raise ValidationError(str(error)) from None
            if not cleaned.get("name"):
                cleaned["name"] = info.name[: AdAccount._meta.get_field("name").max_length]
            self.instance.currency = info.currency
        return cleaned


@admin.register(AdAccount)
class AdAccountAdmin(ModelAdmin):
    form = AdAccountForm
    list_display = ["code", "external_id", "channel", "business_manager", "health", "running", "health_changed_at"]
    list_display_links = ["code", "external_id"]
    list_filter = ["health", "channel", ("business_manager", AliveManagerFilter)]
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

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "business_manager":
            kwargs["queryset"] = BusinessManager.objects.alive()  # A deleted one is offered nowhere.
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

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
