"""Ad account health (SRS §4.2, FR-6.12; ROADMAP M9, Q24).

``disable_account``: Meta disabled an account. In one transaction the
account is marked disabled, everything running on it is halted (its leads
wait in staging; ``campaigns.services.halt_on_account``) and one relaunch
task per ad set opens in the review queue, due in four hours, with a brief
for a healthy account (``reviews.services.open_relaunch_task``).

``restore_account``: Meta reinstated it. It takes new campaigns again;
campaigns already being relaunched stay on their tasks.

ROADMAP Q24 (CONFIRM): staff do both by hand in the admin, with
``manage_master_data``. ``check_health`` (a django-q2 schedule) asks the
network too, through ``AdPlatformClient.account_health``, which the
integration fills in; until then it changes nothing. The broker sees no
change during a relaunch: account health never reaches the portal (§2.2).
"""

import logging

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from campaigns import services as campaign_services
from campaigns.integrations import client_for
from campaigns.integrations.base import IntegrationError

from . import selectors
from .models import AdAccount, Health, HealthChange

logger = logging.getLogger(__name__)

BACK_OFFICE = "accounts.access_back_office"
MANAGE = "accounts.manage_master_data"
REASON_LENGTH = 1000


def may_manage(actor):
    return actor is not None and actor.has_perm(BACK_OFFICE) and actor.has_perm(MANAGE)


def _require(actor):
    if not may_manage(actor):
        raise PermissionDenied


def _reason(reason):
    reason = (reason or "").strip()
    if len(reason) > REASON_LENGTH:
        raise ValidationError(
            _("Keep the reason under %(count)d characters.") % {"count": REASON_LENGTH}, code="reason"
        )
    return reason


def disable_account(actor, account_id, reason="", now=None):
    """Staff mark an account disabled: halt its campaigns and open their relaunch tasks (FR-6.12)."""
    _require(actor)
    return _disable(account_id, _reason(reason), actor=actor, now=now)


@transaction.atomic
def _disable(account_id, reason, *, actor=None, now=None):
    """Returns the ``HealthChange``. Refuses an account already disabled."""
    from reviews import services as review_services

    now = now or timezone.now()
    account = AdAccount.objects.select_for_update().filter(pk=account_id).first()
    if account is None:
        raise ValidationError(_("This ad account no longer exists."), code="missing")
    if account.health == Health.DISABLED:
        raise ValidationError(_("%(code)s is already disabled.") % {"code": account.code}, code="state")
    account.health = Health.DISABLED
    account.health_changed_at = now
    account.save(update_fields=["health", "health_changed_at"])
    halted = campaign_services.halt_on_account(account.pk, now=now)
    for item in halted:
        review_services.open_relaunch_task(
            campaign_id=item["campaign_id"], pool_id=item["pool_id"], from_account_id=account.pk, now=now
        )
    change = HealthChange.objects.create(
        account=account,
        from_health=Health.HEALTHY,
        to_health=Health.DISABLED,
        reason=reason,
        changed_by=actor,
        changed_at=now,
        campaigns_halted=len(halted),
    )
    logger.warning("Ad account %s disabled: %d ad sets halted for relaunch", account.code, len(halted))
    return change


@transaction.atomic
def restore_account(actor, account_id, reason="", now=None):
    """Staff mark a disabled account healthy again (Meta reinstated it). It takes new campaigns."""
    _require(actor)
    reason = _reason(reason)
    now = now or timezone.now()
    account = AdAccount.objects.select_for_update().filter(pk=account_id).first()
    if account is None:
        raise ValidationError(_("This ad account no longer exists."), code="missing")
    if account.health == Health.HEALTHY:
        raise ValidationError(_("%(code)s is already healthy.") % {"code": account.code}, code="state")
    account.health = Health.HEALTHY
    account.health_changed_at = now
    account.save(update_fields=["health", "health_changed_at"])
    return HealthChange.objects.create(
        account=account,
        from_health=Health.DISABLED,
        to_health=Health.HEALTHY,
        reason=reason,
        changed_by=actor,
        changed_at=now,
    )


def check_health(now=None):
    """Ask each network about its healthy accounts; disable those it reports disabled. Returns how many.

    Scheduled in ``leadshub.jobs``. ``AdPlatformClient.account_health``
    returns None until the integration fills it in, so this changes nothing
    until then. One failing call doesn't stop the others.
    """
    disabled = 0
    clients = {}
    for account in selectors.healthy_accounts_to_check():
        client = clients.setdefault(account.channel, client_for(account.channel))
        try:
            health = client.account_health(account)
        except IntegrationError as error:
            logger.warning("Couldn't check ad account %s: %s", account.code, error)
            continue
        if health != Health.DISABLED:
            continue
        try:
            _disable(account.pk, _("Reported disabled by the network."), now=now)
        except ValidationError:
            continue  # disabled by staff in the meantime
        disabled += 1
    return disabled
