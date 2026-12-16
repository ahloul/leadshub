"""The platform's own ad accounts and their health (SRS §4.2, FR-6.10 to FR-6.12; ROADMAP M9).

Campaigns run only on ad accounts the platform owns, spread across several
Meta Business Managers so that one disabled account or manager can't stop
everything (FR-6.10, FR-6.11). Staff keep the list in the admin
(``manage_master_data``). When Meta disables an account, staff mark it
disabled (ROADMAP Q24: by hand until the integration checks it); its
campaigns are halted and relaunched on a healthy account (FR-6.12,
``adops.services``).

Deleting a Business Manager or an account only sets ``deleted_at``: the row
stays for the campaigns and history that point at it, and Connect/Reconnect
or adding it again clears it (``adops.services``).

Internal only: account codes, IDs and health never reach the portal
(SRS §2.2, FR-9.14).
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from campaigns.models import Channel

# A Meta ad account (act_1234567890) or a Google Ads customer ID (123-456-7890).
META_ACCOUNT = RegexValidator(r"^act_\d{4,30}$", _("Enter the Meta ad account as act_ followed by digits."))
GOOGLE_ACCOUNT = RegexValidator(
    r"^\d{3}-\d{3}-\d{4}$", _("Enter the Google Ads customer ID as 123-456-7890.")
)
_FORMATS = {Channel.META: META_ACCOUNT, Channel.GOOGLE: GOOGLE_ACCOUNT}


class Immutable(Exception):
    """A health change is written once and kept (FR-6.12)."""


class Health(models.TextChoices):
    HEALTHY = "healthy", _("Healthy")
    DISABLED = "disabled", _("Disabled")


class SoftDeleteQuerySet(models.QuerySet):
    """``alive()`` and ``deleted()``; the default manager still returns every row."""

    def alive(self):
        return self.filter(deleted_at__isnull=True)

    def deleted(self):
        return self.filter(deleted_at__isnull=False)


def _deleted_fields():
    return (
        models.DateTimeField(_("deleted at"), null=True, blank=True, editable=False),
        models.ForeignKey(
            settings.AUTH_USER_MODEL,
            on_delete=models.SET_NULL,
            null=True,
            blank=True,
            related_name="+",
            editable=False,
            verbose_name=_("deleted by"),
        ),
    )


class BusinessManager(models.Model):
    """A Meta Business Manager that holds some of the platform's ad accounts (FR-6.11).

    US-META-01: connecting it with Facebook Login for Business stores its
    system-user token, encrypted (``ad_channels.crypto``); the Meta
    integration reads it with ``get_token()``. Never render the token: only
    ``masked_token``.
    """

    class TokenStatus(models.TextChoices):
        NONE = "none", _("Not connected")
        VALID = "valid", _("Valid")
        INVALID = "invalid", _("Invalid")

    name = models.CharField(_("name"), max_length=100, unique=True)
    external_id = models.CharField(
        _("Business Manager ID"), max_length=40, blank=True, help_text=_("The ID Meta shows for it.")
    )
    token_ciphertext = models.TextField(blank=True, editable=False)
    token_hint = models.CharField(max_length=4, blank=True, editable=False)
    token_status = models.CharField(
        _("token status"), max_length=16, choices=TokenStatus.choices, default=TokenStatus.NONE, editable=False
    )
    token_checked_at = models.DateTimeField(_("token last checked"), null=True, blank=True, editable=False)
    # Meta's reason when the last check failed. Never contains the token.
    token_error = models.TextField(_("token problem"), blank=True, editable=False)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    deleted_at, deleted_by = _deleted_fields()

    objects = SoftDeleteQuerySet.as_manager()

    class Meta:
        verbose_name = _("Business Manager")
        verbose_name_plural = _("Business Managers")
        ordering = ["name"]
        constraints = [
            # Connecting matches by Meta's ID; hand-added ones may leave it blank.
            models.UniqueConstraint(
                fields=["external_id"], condition=~Q(external_id=""), name="unique_business_manager_id"
            ),
        ]

    def __str__(self):
        return self.name

    def set_token(self, token):
        from ad_channels import crypto

        self.token_ciphertext = crypto.encrypt(token)
        self.token_hint = token[-4:]

    def get_token(self):
        from ad_channels import crypto

        return crypto.decrypt(self.token_ciphertext)

    @property
    def masked_token(self):
        return f"••••{self.token_hint}" if self.token_hint else ""

    @property
    def is_deleted(self):
        return self.deleted_at is not None

    @property
    def has_valid_token(self):
        return self.token_status == self.TokenStatus.VALID and bool(self.token_ciphertext)


class AdAccount(models.Model):
    """One of the platform's ad accounts on Meta or Google (FR-6.10). Quoted by its code, e.g. ACC-03."""

    channel = models.CharField(_("channel"), max_length=10, choices=Channel.choices, default=Channel.META)
    external_id = models.CharField(
        _("account ID"),
        max_length=40,
        help_text=_("Meta: act_1234567890. Google Ads: the customer ID, 123-456-7890."),
    )
    name = models.CharField(_("name"), max_length=100, blank=True)
    business_manager = models.ForeignKey(
        BusinessManager,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ad_accounts",
        verbose_name=_("Business Manager"),
        help_text=_("Required for Meta accounts."),
    )
    # Meta's billing currency (USD, EGP, ...), read from Meta when the account
    # is added; the launch converts the USD budget with it (US-META-02).
    currency = models.CharField(_("currency"), max_length=3, blank=True)
    health = models.CharField(_("health"), max_length=10, choices=Health.choices, default=Health.HEALTHY)
    health_changed_at = models.DateTimeField(_("health changed at"), null=True, blank=True)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)
    deleted_at, deleted_by = _deleted_fields()

    objects = SoftDeleteQuerySet.as_manager()

    class Meta:
        verbose_name = _("ad account")
        verbose_name_plural = _("ad accounts")
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["channel", "external_id"], name="unique_ad_account_id"),
        ]
        indexes = [models.Index(fields=["channel", "health"], name="ad_account_health_idx")]

    def __str__(self):
        return f"{self.code} · {self.external_id}"

    @property
    def code(self):
        """The reference staff quote, e.g. ACC-03 (SRS §4.2)."""
        return f"ACC-{self.pk:02d}" if self.pk else "ACC-…"

    @property
    def is_deleted(self):
        return self.deleted_at is not None

    @property
    def is_healthy(self):
        return self.health == Health.HEALTHY

    def clean(self):
        super().clean()
        errors = {}
        validator = _FORMATS.get(self.channel)
        if validator is not None and self.external_id:
            try:
                validator(self.external_id)
            except ValidationError as error:
                errors["external_id"] = error.messages
        if self.channel == Channel.META and self.business_manager_id is None:
            errors["business_manager"] = _("A Meta ad account belongs to a Business Manager.")
        if errors:
            raise ValidationError(errors)


class HealthChange(models.Model):
    """When an account was marked disabled or healthy again, by whom and why (FR-6.12). Never changed."""

    account = models.ForeignKey(
        AdAccount, on_delete=models.PROTECT, related_name="health_changes", verbose_name=_("ad account")
    )
    from_health = models.CharField(_("from"), max_length=10, choices=Health.choices)
    to_health = models.CharField(_("to"), max_length=10, choices=Health.choices)
    reason = models.TextField(_("reason"), blank=True)
    # Empty when the network's own check found it (the integration, ROADMAP Q24).
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("changed by"),
    )
    changed_at = models.DateTimeField(_("changed at"), default=timezone.now)
    campaigns_halted = models.PositiveIntegerField(_("campaigns halted"), default=0)

    class Meta:
        verbose_name = _("health change")
        verbose_name_plural = _("health changes")
        ordering = ["-changed_at", "-pk"]

    def __str__(self):
        return f"{self.account.code}: {self.get_from_health_display()} → {self.get_to_health_display()}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise Immutable(_("This record can't be changed."))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise Immutable(_("This record can't be deleted."))
