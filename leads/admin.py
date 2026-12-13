"""Lead routing in the admin, for internal staff (FR-7.6, FR-7.9; ROADMAP M7).

- Incoming leads: what the networks sent, with the ones waiting for their
  campaign first. Ids and status only: no names or phone numbers, since no
  office owns these leads yet. "Route again" queues them once more (it needs
  ``manage_master_data``, like mapping the ad set).
- Routing draws: the immutable log of every draw, with its seed and weights.
- Organic batches: what media buyers uploaded.

Brokers' leads themselves are never shown in the admin: they are personal
data of one office, worked in the client portal.
"""

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Case, IntegerField, Value, When
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from unfold.admin import ModelAdmin

from . import services
from .models import InboundLead, InboundStatus, LeadBatch, RoutingDrawLog


class ReadOnlyAdmin(ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(InboundLead)
class InboundLeadAdmin(ReadOnlyAdmin):
    list_display = ["external_id", "source", "routing_id", "status", "attempts", "received_at", "processed_at"]
    list_filter = ["status", "source", "is_test"]
    search_fields = ["external_id", "routing_id"]
    # The payload and details hold the person's answers: not shown.
    fields = [
        "source", "external_id", "routing_id", "status", "error", "attempts", "is_test",
        "received_at", "processed_at",
    ]
    readonly_fields = fields
    actions = ["route_again"]

    def get_queryset(self, request):
        waiting_first = Case(
            When(status__in=[InboundStatus.UNMAPPED, InboundStatus.FAILED], then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        )
        return super().get_queryset(request).order_by(waiting_first, "-received_at", "-pk")

    def has_route_permission(self, request):
        return request.user.has_perm(services.ROUTE_AGAIN)

    @admin.action(description=_("Route the selected leads again"), permissions=["route"])
    def route_again(self, request, queryset):
        try:
            count = services.route_again(request.user, list(queryset.values_list("pk", flat=True)))
        except PermissionDenied:
            self.message_user(request, _("You may not route leads."), messages.ERROR)
            return
        self.message_user(
            request,
            ngettext("%(count)d lead queued.", "%(count)d leads queued.", count) % {"count": count},
        )


@admin.register(RoutingDrawLog)
class RoutingDrawLogAdmin(ReadOnlyAdmin):
    list_display = ["executed_at", "lead_code", "routing_id", "pool", "drawn_office", "drawn_weight"]
    list_filter = ["drawn_office"]
    search_fields = ["routing_id", "seed"]
    list_select_related = ["lead", "pool", "drawn_office"]
    fields = ["lead_code", "routing_id", "pool", "drawn_office", "drawn_weight", "seed", "weights", "executed_at"]
    readonly_fields = fields

    @admin.display(description=_("lead"), ordering="lead_id")
    def lead_code(self, obj):
        return obj.lead.code


@admin.register(LeadBatch)
class LeadBatchAdmin(ReadOnlyAdmin):
    list_display = ["file_name", "row_count", "platform_campaign", "pool", "uploaded_by", "uploaded_at"]
    list_select_related = ["platform_campaign__request", "pool", "uploaded_by"]
    fields = ["file_name", "row_count", "platform_campaign", "pool", "uploaded_by", "uploaded_at"]
    readonly_fields = fields


def waiting_badge(request):
    """Sidebar badge: leads waiting for their campaign, or failed (settings.UNFOLD)."""
    from . import selectors

    return selectors.waiting_count() or None
