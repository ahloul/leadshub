"""Leads: the broker's CRM and the routing that fills it (SRS §3.3, §4.3, §6.1, §6.2; ROADMAP M5, M7).

- ``InboundLead``: what a network sent, stored first and as received
  (FR-7.6). One per network lead id, so a repeated webhook creates nothing.
  It waits here (``unmapped``) while its ad set belongs to no campaign, and is
  routed again when a media buyer records that campaign. Internal only: it
  holds personal data before any office owns it.
- ``Lead``: a customer lead in one office's pipeline (FR-9.1), with the six
  §3.3 stages. No uniqueness on the person: the same person registering
  twice is two leads (FR-7.11).
- ``LeadEvent``: every change to a lead (stage, note, assignment), with who
  and when. Never changed or deleted; the Feedback Score (ROADMAP M8) is
  computed from it.
- ``RoutingDrawLog``: the weighted draw for each delivered lead, with the
  seed and the weights, so it can be replayed (FR-7.8, FR-7.9). Never
  changed or deleted.
- ``LeadBatch``: an organic batch a media buyer uploaded (ROADMAP Q15).

The money fields on ``Lead`` stay empty until ROADMAP Q4 is answered.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class Immutable(ValidationError):
    """An audit row (``LeadEvent``, ``RoutingDrawLog``) can't be changed or deleted."""


class ImmutableModel(models.Model):
    """Rows that are written once (FR-7.9). The admin shows them read only."""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.pk is not None and not self._state.adding:
            raise Immutable(_("This record can't be changed."))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise Immutable(_("This record can't be deleted."))


class Source(models.TextChoices):
    META = "meta", _("Meta")
    GOOGLE = "google", _("Google")
    ORGANIC = "organic", _("Organic upload")


class Stage(models.TextChoices):
    """The pipeline stages, in order (SRS §3.3)."""

    NEW = "new", _("New")
    CONTACTED = "contacted", _("Contacted")
    SERIOUS = "serious", _("Serious")
    SITE_VISIT = "site_visit", _("Site Visit")
    CLOSED_WON = "closed_won", _("Closed Won")
    NOT_INTERESTED = "not_interested", _("Not Interested")


class InboundStatus(models.TextChoices):
    RECEIVED = "received", _("Received")
    UNMAPPED = "unmapped", _("Waiting for its campaign")
    DELIVERED = "delivered", _("Delivered")
    FAILED = "failed", _("Failed")
    # ROADMAP M7 (decided 2026-12-13): a network's test lead (Google's "Send
    # test data") is kept for staff to see but never reaches a broker.
    TEST = "test", _("Test lead, not routed")


class InboundLead(models.Model):
    """One lead as a network sent it, before it reaches an office (FR-7.6)."""

    source = models.CharField(_("source"), max_length=10, choices=Source.choices)
    external_id = models.CharField(
        _("network lead ID"), max_length=128, help_text=_("Meta's leadgen_id, or Google's lead_id.")
    )
    # Meta's adset_id, or the Google Ads campaign ID: how the lead finds its
    # campaign (FR-7.6). Empty until the details are fetched.
    routing_id = models.CharField(_("routing ID"), max_length=128, blank=True, db_index=True)
    payload = models.JSONField(_("webhook payload"), default=dict, blank=True)
    details = models.JSONField(_("lead details"), null=True, blank=True)
    status = models.CharField(
        _("status"), max_length=10, choices=InboundStatus.choices, default=InboundStatus.RECEIVED
    )
    error = models.TextField(_("last error"), blank=True)
    attempts = models.PositiveIntegerField(_("attempts"), default=0)
    is_test = models.BooleanField(_("test lead"), default=False)
    # The first ping, for the 60-second delivery target (FR-7.12).
    received_at = models.DateTimeField(_("received at"), default=timezone.now)
    processed_at = models.DateTimeField(_("processed at"), null=True, blank=True)

    class Meta:
        verbose_name = _("incoming lead")
        verbose_name_plural = _("incoming leads")
        ordering = ["-received_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["source", "external_id"], name="unique_inbound_lead")
        ]
        indexes = [models.Index(fields=["status", "received_at"], name="inbound_status_idx")]

    def __str__(self):
        return f"{self.get_source_display()} {self.external_id}"


class LeadBatch(models.Model):
    """Organic leads a media buyer uploaded as one CSV (ROADMAP Q15)."""

    file_name = models.CharField(_("file name"), max_length=255)
    row_count = models.PositiveIntegerField(_("rows"), default=0)
    # Where the batch went: a request's campaign, or a pool (each lead drawn).
    platform_campaign = models.ForeignKey(
        "campaigns.PlatformCampaign",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("campaign"),
    )
    pool = models.ForeignKey(
        "campaigns.CampaignPool",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("pool"),
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("uploaded by"),
    )
    uploaded_at = models.DateTimeField(_("uploaded at"), default=timezone.now)

    class Meta:
        verbose_name = _("organic lead batch")
        verbose_name_plural = _("organic lead batches")
        ordering = ["-uploaded_at", "-pk"]

    def __str__(self):
        return f"{self.file_name} ({self.row_count})"


class Lead(models.Model):
    """A customer lead in one office's CRM (SRS §3.3, §6.2 LeadRecord)."""

    office = models.ForeignKey(
        "accounts.BrokerOffice", on_delete=models.PROTECT, related_name="leads", verbose_name=_("office")
    )
    request = models.ForeignKey(
        "campaigns.Campaign",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="leads",
        verbose_name=_("campaign request"),
    )
    # Q14 (CONFIRM): the owner sees every lead and assigns them; a member sees their own.
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_leads",
        verbose_name=_("assigned to"),
    )
    source = models.CharField(_("source"), max_length=10, choices=Source.choices)
    external_id = models.CharField(_("network lead ID"), max_length=128, blank=True)
    routing_id = models.CharField(_("routing ID"), max_length=128, blank=True, db_index=True)
    batch = models.ForeignKey(
        LeadBatch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="leads",
        verbose_name=_("batch"),
    )
    full_name = models.CharField(_("name"), max_length=255, blank=True)
    phone_number = models.CharField(_("phone"), max_length=64, blank=True)
    email = models.EmailField(_("email"), blank=True)
    # The form's other questions, as label → answer.
    answers = models.JSONField(_("answers"), default=dict, blank=True)
    stage = models.CharField(_("stage"), max_length=20, choices=Stage.choices, default=Stage.NEW)
    is_organic = models.BooleanField(_("organic"), default=False)
    # ROADMAP Q4 (OPEN): stay empty until the business says what they hold.
    charged_amount_usd = models.DecimalField(
        _("charge (USD)"), max_digits=8, decimal_places=2, null=True, blank=True
    )
    signup_day_fx_rate = models.DecimalField(
        _("sign-up day rate"), max_digits=8, decimal_places=4, null=True, blank=True
    )
    signed_up_at = models.DateTimeField(_("signed up at"), null=True, blank=True)
    received_at = models.DateTimeField(_("received at"), null=True, blank=True)
    created_at = models.DateTimeField(_("delivered at"), default=timezone.now)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        verbose_name = _("lead")
        verbose_name_plural = _("leads")
        ordering = ["-created_at", "-pk"]
        constraints = [
            # One lead per network lead; uploads and other sources have no ID.
            models.UniqueConstraint(
                fields=["source", "external_id"],
                condition=~models.Q(external_id=""),
                name="unique_lead_external_id",
            )
        ]
        indexes = [
            models.Index(fields=["office", "stage", "created_at"], name="lead_office_stage_idx"),
            models.Index(fields=["office", "assigned_to"], name="lead_office_assignee_idx"),
        ]

    def __str__(self):
        return self.code

    @property
    def code(self):
        """The reference brokers quote, e.g. LD-48213 (SRS §6.2)."""
        return f"LD-{self.pk:05d}" if self.pk else "LD-…"

    @property
    def delivery_seconds(self):
        """Seconds from the network's first ping to delivery (FR-7.12), or None."""
        if not self.received_at:
            return None
        return max(0.0, (self.created_at - self.received_at).total_seconds())

    @property
    def is_open(self):
        return self.stage not in (Stage.CLOSED_WON, Stage.NOT_INTERESTED)


class EventKind(models.TextChoices):
    CREATED = "created", _("Delivered")
    STAGE = "stage", _("Stage changed")
    NOTE = "note", _("Note")
    ASSIGNED = "assigned", _("Assigned")


class LeadEvent(ImmutableModel):
    """One change to a lead, with who and when (ROADMAP M5; the M8 Feedback Score reads it)."""

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="events", verbose_name=_("lead"))
    kind = models.CharField(_("kind"), max_length=10, choices=EventKind.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("by"),
    )
    from_stage = models.CharField(_("from"), max_length=20, choices=Stage.choices, blank=True)
    to_stage = models.CharField(_("to"), max_length=20, choices=Stage.choices, blank=True)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("assigned to"),
    )
    note = models.TextField(_("note"), blank=True)
    created_at = models.DateTimeField(_("at"), default=timezone.now)

    class Meta:
        verbose_name = _("lead history entry")
        verbose_name_plural = _("lead history")
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.lead_id} {self.kind}"


class RoutingDrawLog(ImmutableModel):
    """The draw that chose a lead's office (FR-7.8, FR-7.9, §6.2 RoutingDrawLog).

    ``weights`` lists every candidate in draw order: office, request,
    ``cents`` (the daily budget in cents) and ``weight``. ``leads.routing.replay``
    gives the same winner from ``seed`` and ``weights``.
    """

    lead = models.OneToOneField(
        Lead, on_delete=models.PROTECT, related_name="draw", verbose_name=_("lead")
    )
    routing_id = models.CharField(_("routing ID"), max_length=128)
    pool = models.ForeignKey(
        "campaigns.CampaignPool",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("pool"),
    )
    seed = models.CharField(_("seed"), max_length=128)
    weights = models.JSONField(_("weights"))
    drawn_office = models.ForeignKey(
        "accounts.BrokerOffice", on_delete=models.PROTECT, related_name="+", verbose_name=_("drawn office")
    )
    drawn_weight = models.DecimalField(_("drawn weight"), max_digits=5, decimal_places=4)
    executed_at = models.DateTimeField(_("executed at"), default=timezone.now)

    class Meta:
        verbose_name = _("routing draw")
        verbose_name_plural = _("routing draws")
        ordering = ["-executed_at", "-pk"]

    def __str__(self):
        return f"{self.routing_id} → {self.drawn_office_id}"
