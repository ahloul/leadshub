"""The Meta client (docs/INTEGRATIONS.md, docs/INTEGRATION_GUIDE.md).

Every Meta call goes through the SDK code in ``ad_channels.meta_ads``. Tokens
are the system-user tokens stored on ``adops.BusinessManager`` by Facebook
Login for Business (US-META-01); there is no token in the settings.
"""

import logging

from ad_channels import build as meta_build
from ad_channels.meta_ads import sync as meta_sync
from ad_channels.meta_ads.client import MetaError
from adops import selectors as adops_selectors
from adops import services as adops_services

from .base import AdPlatformClient, IntegrationError

logger = logging.getLogger(__name__)

ACTIVE = 1  # Meta's account_status for an account that can run ads.

# Meta has no API for Lead Access Manager: a business admin allows the app by
# hand, so a lead it can't read says where (decided 2026-12-18).
LEADS_ACCESS_HINT = (
    "If the Page restricts Leads access, a business admin must allow LeadsHub's Meta app there: "
    "Business settings → Integrations → Leads access → the Page → CRMs."
)


def _no_access(error):
    """Meta's "can't read this object" answers: 100/33 (missing permissions), 10 and 200 (permission errors)."""
    if error is None:
        return False
    return (error.code == 100 and error.subcode == 33) or error.code in (10, 200)


def _note_rejected(manager, error):
    """The token expired or was revoked: mark it, so it isn't tried again until reconnected.

    Only ``token_invalid`` (190, 102): a permission error (10, 200) means this
    token can't see that object, which is expected when trying each manager.
    """
    if error.token_invalid:
        adops_services.record_token_check(manager, error=str(error), rejected=True)


class MetaClient(AdPlatformClient):
    builds_on_network = True

    def launch(self, campaign, *, ad_account, page_id="", lead_form_id="", settings=None, launched_by=None):
        """Build the campaign on Meta on ``ad_account`` and return its ad set ID (US-META-02, FR-6.10).

        Spends the buyer's budget (by default ``campaign.platform_budget_usd``,
        ROADMAP Q2; the broker's request limits nothing, owner 2026-12-15). A failed
        build is kept and resumes on the next call (``ad_channels.build``).
        """
        try:
            launch = meta_build.build(
                campaign, ad_account=ad_account, page_id=page_id, lead_form_id=lead_form_id,
                settings=settings, launched_by=launched_by,
            )
        except meta_build.LaunchError as error:
            raise IntegrationError(str(error)) from None
        return launch.meta_adset_id

    def _switch(self, campaign, status):
        try:
            meta_build.set_status(campaign, status)
        except meta_build.LaunchError as error:
            raise IntegrationError(str(error)) from None

    def can_switch(self, campaign):
        """True when LeadsHub built it on Meta and it hasn't been archived."""
        return meta_build.switchable(campaign)

    def built_campaign(self, external_id):
        return meta_build.campaign_with_adset(external_id)

    def pause(self, campaign):
        self._switch(campaign, meta_build.MetaLaunch.Status.PAUSED)

    def resume(self, campaign):
        self._switch(campaign, meta_build.MetaLaunch.Status.ACTIVE)

    def end(self, campaign):
        """ARCHIVED on Meta; the ad set ID keeps routing late leads (M7)."""
        self._switch(campaign, meta_build.MetaLaunch.Status.ARCHIVED)

    def account_health(self, account):
        """``"healthy"`` when ``account_status`` is 1, ``"disabled"`` otherwise (FR-6.12, ROADMAP Q24).

        None when its Business Manager has no working token: a broken token
        must never halt every account.
        """
        manager = account.business_manager
        if manager is None or not manager.has_valid_token:
            return None
        try:
            status = meta_sync.client_for(manager.get_token()).account_status(account.external_id)
        except MetaError as error:
            if error.token_invalid:
                _note_rejected(manager, error)
                return None
            raise IntegrationError(f"Meta couldn't report on {account.code}: {error}") from None
        return "healthy" if status == ACTIVE else "disabled"

    def fetch_lead(self, lead_id):
        """The lead's JSON, read with the first connected Business Manager whose token can (FR-7.6).

        The webhook gives only the lead id, so each connected manager is
        tried, oldest first (decided 2026-12-14).
        """
        managers = list(adops_selectors.connected_business_managers())
        if not managers:
            raise IntegrationError(
                "No Business Manager is connected with Facebook. Connect one under Ad accounts → Business Managers."
            )
        last = None
        for manager in managers:
            try:
                return meta_sync.client_for(manager.get_token()).get_lead(lead_id)
            except MetaError as error:
                _note_rejected(manager, error)
                last = error
                logger.info("Business Manager %s couldn't read lead %s: %s", manager.pk, lead_id, error)
        hint = f" {LEADS_ACCESS_HINT}" if _no_access(last) else ""
        raise IntegrationError(
            f"No connected Business Manager could read lead {lead_id} ({len(managers)} tried): {last}{hint}"
        )
