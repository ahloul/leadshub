"""The Meta integration's own records (US-META-02).

Business Managers and ad accounts live in ``adops`` (decided 2026-12-14);
this app keeps only what the Meta integration needs on top of them.
"""

import datetime
import secrets
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


def new_name_key() -> str:
    """Six random hex characters that make a build's names on Meta its own.

    The request code alone repeats after a database reset and in every
    environment sharing an ad account, so a lookup by name found another
    build's ad set (2026-12-16).
    """
    return secrets.token_hex(3)


class MetaLaunch(models.Model):
    """One LeadsHub campaign built on Meta by the media buying team (US-META-02).

    Each Meta ID is saved the moment Meta returns it, so a build that fails
    halfway resumes from the last saved step instead of creating duplicates.
    ``meta_adset_id`` is the routing key lead delivery matches on (FR-7.6).
    """

    class Status(models.TextChoices):
        BUILDING = "building", _("Building")
        BUILD_FAILED = "build_failed", _("Build failed")
        ACTIVE = "active", _("Active")
        PAUSED = "paused", _("Paused")
        ARCHIVED = "archived", _("Stopped")

    # A build left "building" this long ago crashed; it may be resumed.
    STALE_AFTER = datetime.timedelta(minutes=5)
    TITLE_MAX = 100

    campaign = models.OneToOneField(
        "campaigns.Campaign",
        on_delete=models.PROTECT,
        related_name="meta_launch",
        verbose_name=_("campaign"),
    )
    ad_account = models.ForeignKey(
        "adops.AdAccount",
        on_delete=models.PROTECT,  # Nothing a campaign uses can be deleted.
        related_name="meta_launches",
        verbose_name=_("ad account"),
    )
    page_id = models.CharField(_("Facebook page ID"), max_length=64)
    page_name = models.CharField(_("Facebook page"), max_length=255, blank=True)
    instagram_actor_id = models.CharField(_("Instagram account ID"), max_length=64, blank=True)
    lead_form_id = models.CharField(_("lead form ID"), max_length=64)
    lead_form_name = models.CharField(_("lead form"), max_length=255, blank=True)

    # The media buyer's name for the campaign and the random key, both fixed
    # once the build starts: a resumed build finds its own objects by
    # ``meta_name`` after a lost reply.
    title = models.CharField(_("name on Meta"), max_length=TITLE_MAX, blank=True)
    name_key = models.CharField(_("name key"), max_length=12, blank=True, editable=False)

    meta_campaign_id = models.CharField(_("Meta campaign ID"), max_length=64, blank=True)
    meta_adset_id = models.CharField(_("Meta ad set ID"), max_length=64, blank=True, db_index=True)
    # One entry per creative: {creative_pk, image_hash, video_id, creative_id, ad_id}.
    ads = models.JSONField(_("ads"), default=list, blank=True)
    # Interest names from the audience preset that Meta didn't recognise.
    skipped_interests = models.JSONField(_("interests not found on Meta"), default=list, blank=True)

    status = models.CharField(
        _("status"), max_length=16, choices=Status.choices, default=Status.BUILDING, db_index=True
    )
    # Meta's reason, token scrubbed (MetaError).
    last_error = models.TextField(_("last error"), blank=True)

    # What is on Meta now.
    budget_kind = models.CharField(_("budget type"), max_length=10)
    budget_usd = models.DecimalField(_("budget (USD)"), max_digits=10, decimal_places=2)
    ends_on = models.DateField(_("end date"), null=True, blank=True)

    # Who pressed "Build on Meta"; empty for a build started by the system.
    launched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="+",
        verbose_name=_("launched by"),
    )
    launched_at = models.DateTimeField(_("launched at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)
    meta_status_checked_at = models.DateTimeField(_("last checked on Meta"), null=True, blank=True)
    # Meta's own effective_status at the last refresh (ACTIVE, PAUSED, DELETED…).
    meta_status = models.CharField(_("status on Meta"), max_length=32, blank=True)
    # The media buyer's settings for Meta, inside the broker's approval (launch
    # settings spec). The broker's Campaign is never rewritten: budget_usd and
    # ends_on above also hold the media buyer's values.
    starts_on = models.DateField(_("start date"), null=True, blank=True)
    interests = models.JSONField(_("interests"), default=list, blank=True)
    creative_ids = models.JSONField(_("creatives"), default=list, blank=True)
    # The ad account's currency and the EGP-per-USD rate locked at the first
    # build, so a later change to the rate setting never moves a running budget.
    currency = models.CharField(_("ad account currency"), max_length=3, default="USD")
    fx_rate = models.DecimalField(_("rate (per USD)"), max_digits=12, decimal_places=4, default=Decimal("1"))

    class Meta:
        ordering = ["-launched_at"]
        verbose_name = _("Meta launch")
        verbose_name_plural = _("Meta launches")

    def __str__(self) -> str:
        return f"{self.campaign_id} on {self.ad_account_id} ({self.status})"

    @property
    def meta_name(self) -> str:
        """The campaign's and ad set's name on Meta, e.g. "LH-C-0002 · Spring push · 3f9a2c"."""
        return " · ".join(part for part in (self.campaign.code, self.title, self.name_key) if part)

    def is_stale_build(self, now=None) -> bool:
        """A build that has said "building" for over five minutes crashed (Review Focus 1)."""
        now = now or timezone.now()
        return self.status == self.Status.BUILDING and self.updated_at < now - self.STALE_AFTER
