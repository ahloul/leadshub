"""The Meta client (docs/INTEGRATIONS.md, docs/INTEGRATION_GUIDE.md).

Every Meta call goes through the SDK code in ``ad_channels.meta_ads``. Tokens
are the system-user tokens stored on ``adops.BusinessManager`` by Facebook
Login for Business (US-META-01); there is no token in the settings.
"""

import logging

from ad_channels.meta_ads import sync as meta_sync
from ad_channels.meta_ads.client import MetaError
from adops import selectors as adops_selectors
from adops import services as adops_services

from .base import AdPlatformClient, IntegrationError

logger = logging.getLogger(__name__)

ACTIVE = 1  # Meta's account_status for an account that can run ads.


def _note_rejected(manager, error):
    """The token expired or was revoked: mark it, so it isn't tried again until reconnected.

    Only ``token_invalid`` (190, 102): a permission error (10, 200) means this
    token can't see that object, which is expected when trying each manager.
    """
    if error.token_invalid:
        adops_services.record_token_check(manager, error=str(error), rejected=True)


class MetaClient(AdPlatformClient):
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
        raise IntegrationError(f"No connected Business Manager could read lead {lead_id} ({len(managers)} tried): {last}")
