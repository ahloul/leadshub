"""Ad account health (SRS §4.2, FR-6.12; ROADMAP M9, Q24).

``disable_account``: Meta disabled an account. In one transaction the
account is marked disabled, everything running on it is halted (its leads
wait in staging; ``campaigns.services.halt_on_account``) and one relaunch
task per ad set opens in the review queue, due in four hours, with a brief
for a healthy account (``reviews.services.open_relaunch_task``).

``delete_ad_accounts`` / ``delete_business_managers`` (§4.2): staff stop using
an account or a manager. Only ``deleted_at`` is set, so campaign history keeps
pointing at it, and it is refused while anything runs on it. Nothing changes
on Meta. Connect/Reconnect brings them back (``store_meta_token``,
``load_meta_ad_accounts``).

``restore_account``: Meta reinstated it. It takes new campaigns again;
campaigns already being relaunched stay on their tasks.

ROADMAP Q24 (CONFIRM): staff do both by hand in the admin, with
``manage_master_data``. ``check_health`` (a django-q2 schedule) asks the
network too, through ``AdPlatformClient.account_health``, which the
integration fills in; until then it changes nothing. The broker sees no
change during a relaunch: account health never reaches the portal (§2.2).
"""

import logging
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from campaigns import services as campaign_services
from campaigns.integrations import client_for
from campaigns.integrations.base import IntegrationError

from . import selectors
from .models import AdAccount, BusinessManager, Health, HealthChange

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


def account_delete_blockers(accounts):
    """One message per account in ``accounts`` that can't be deleted, naming what runs on it (§4.2)."""
    blocked = []
    for account in accounts:
        running = selectors.running_on([account.pk])
        if running.any:
            blocked.append(
                _("%(code)s can't be deleted while something runs on it: %(what)s. "
                  "Stop or move them first, then delete it.")
                % {"code": account.code, "what": running.describe()}
            )
    return blocked


def manager_delete_blockers(managers):
    """One message per Business Manager in ``managers`` with anything running on its ad accounts."""
    blocked = []
    for manager in managers:
        running = selectors.running_on(manager.ad_accounts.alive().values_list("pk", flat=True))
        if running.any:
            blocked.append(
                _("%(bm)s can't be deleted while something runs on its ad accounts: %(what)s. "
                  "Stop or move them first, then delete it.")
                % {"bm": manager, "what": running.describe()}
            )
    return blocked


def _mark_deleted(obj, actor, now, *more_fields):
    obj.deleted_at, obj.deleted_by = now, actor
    obj.save(update_fields=["deleted_at", "deleted_by", *more_fields])


@transaction.atomic
def delete_ad_accounts(actor, account_ids, now=None) -> int:
    """Soft delete the ad accounts ``account_ids``; returns how many were deleted.

    Already deleted ones are skipped. If anything runs on any of them
    (checked now, with the rows locked), none is deleted: ``ValidationError``
    with one message per blocked account.
    """
    _require(actor)
    accounts = list(AdAccount.objects.alive().select_for_update().filter(pk__in=account_ids).order_by("pk"))
    blocked = account_delete_blockers(accounts)
    if blocked:
        raise ValidationError(blocked, code="running")
    now = now or timezone.now()
    for account in accounts:
        _mark_deleted(account, actor, now)
    logger.info("%s deleted ad accounts %s", actor, [account.code for account in accounts])
    return len(accounts)


@transaction.atomic
def delete_business_managers(actor, manager_ids, now=None) -> int:
    """Soft delete the Business Managers ``manager_ids`` with their ad accounts; returns how many.

    Their tokens are forgotten. Refused like ``delete_ad_accounts`` if
    anything runs on any of their accounts.
    """
    _require(actor)
    managers = list(
        BusinessManager.objects.alive().select_for_update().filter(pk__in=manager_ids).order_by("pk")
    )
    accounts = list(
        AdAccount.objects.alive().select_for_update().filter(business_manager__in=managers).order_by("pk")
    )
    blocked = manager_delete_blockers(managers)
    if blocked:
        raise ValidationError(blocked, code="running")
    now = now or timezone.now()
    for account in accounts:
        _mark_deleted(account, actor, now)
    for manager in managers:
        manager.token_ciphertext = manager.token_hint = manager.token_error = ""
        manager.token_status = BusinessManager.TokenStatus.NONE
        _mark_deleted(manager, actor, now, "token_ciphertext", "token_hint", "token_error", "token_status")
    logger.info("%s deleted Business Managers %s", actor, [manager.name for manager in managers])
    return len(managers)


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


# Facebook Login for Business (US-META-01, FR-6.10). The Meta integration
# (ad_channels.meta_ads.sync) makes every Meta call first, then stores what
# Meta answered here. The admin checks the person's model permissions.

NAME_LENGTH = BusinessManager._meta.get_field("name").max_length


def _free_name(name, business_id):
    """Meta's name, cut to fit and made unique among the Business Managers."""
    name = (name or business_id)[:NAME_LENGTH]
    if not BusinessManager.objects.filter(name=name).exists():
        return name
    suffix = f" ({business_id})"
    return name[: NAME_LENGTH - len(suffix)] + suffix


def deleted_ad_account(channel, external_id):
    """The deleted account with this ID, which adding it again brings back, or None."""
    return AdAccount.objects.deleted().filter(channel=channel, external_id=external_id).first()


def deleted_business_manager(external_id):
    """The deleted Business Manager with this Meta ID, which adding it again brings back, or None."""
    if not external_id:
        return None
    return BusinessManager.objects.deleted().filter(external_id=external_id).first()


def undelete(obj):
    """Clear ``deleted_at`` / ``deleted_by`` on ``obj``; the caller saves it."""
    obj.deleted_at = obj.deleted_by = None


@transaction.atomic
def store_meta_token(*, business_id, name, token, expected=None, may_replace=lambda bm: True):
    """Save the token Facebook Login gave for ``business_id``. Returns ``(manager, created)``.

    Attaches it to the Business Manager with that Meta ID (connected before or
    typed in by hand), or creates one. ``expected`` is the one being
    reconnected; ``may_replace(manager)`` says whether the person may replace
    an existing manager's token. Raises ``ValidationError`` when refused.
    A deleted manager comes back (§4.2); it has no token left to replace.
    """
    manager = BusinessManager.objects.select_for_update().filter(external_id=business_id).first()
    if expected is not None and (manager is None or manager.pk != expected.pk):
        raise ValidationError(
            _("You picked a different business than %(bm)s. Nothing was changed.") % {"bm": expected},
            code="different",
        )
    created = manager is None
    if not created and not manager.is_deleted and not may_replace(manager):
        raise ValidationError(
            _("%(bm)s is already connected, and you may not change it. Nothing was changed.") % {"bm": manager},
            code="replace",
        )
    if created:
        manager = BusinessManager(name=_free_name(name, business_id), external_id=business_id)
    undelete(manager)
    manager.set_token(token)
    manager.token_status = BusinessManager.TokenStatus.VALID
    manager.token_error = ""
    manager.token_checked_at = timezone.now()
    manager.save()
    return manager, created


@dataclass(frozen=True)
class LoadResult:
    """What ``load_meta_ad_accounts`` did: accounts created, updated and left with another manager.

    ``restored``: deleted accounts brought back, also counted in ``updated``.
    """

    created: int = 0
    updated: int = 0
    skipped: int = 0
    restored: int = 0


ACCOUNT_NAME_LENGTH = AdAccount._meta.get_field("name").max_length
_META_ACTIVE = 1  # Meta's account_status for an active account.
_OWNED = "owned"  # ad_channels.meta_ads.client.OWNED; adops doesn't import the Meta SDK code.


@transaction.atomic
def load_meta_ad_accounts(manager, accounts, *, now=None) -> LoadResult:
    """Save the ad accounts Meta lists for ``manager`` after Connect/Reconnect (US-META-01, FR-6.10).

    ``accounts`` are ``AdAccountInfo``: ``id`` (act_…), ``name``, ``status``,
    ``ownership`` and ``currency``. A new account is healthy when Meta says it
    is active, otherwise disabled (decided 2026-12-15). A known one gets its
    name and currency; its health stays with the health check and the admin's
    disable action, which halt campaigns. An account under another manager
    (or none) moves here only if this business owns it, or it had none.
    Accounts Meta no longer lists, and Google accounts, are left alone.
    A deleted account Meta lists comes back (§4.2), keeping its health.
    """
    now = now or timezone.now()
    by_id = {info.id: info for info in accounts}
    existing = {
        account.external_id: account
        for account in AdAccount.objects.select_for_update().filter(channel="meta", external_id__in=by_id)
    }
    created = updated = skipped = restored = 0
    for external_id, info in by_id.items():
        name = (info.name or "")[:ACCOUNT_NAME_LENGTH]
        account = existing.get(external_id)
        if account is None:
            healthy = info.status == _META_ACTIVE
            AdAccount.objects.create(
                channel="meta",
                external_id=external_id,
                name=name,
                currency=info.currency or "",
                business_manager=manager,
                health=Health.HEALTHY if healthy else Health.DISABLED,
                health_changed_at=None if healthy else now,
            )
            created += 1
            continue
        moves_here = account.business_manager_id in (None, manager.pk) or info.ownership == _OWNED
        if not moves_here:
            skipped += 1
            continue
        if account.is_deleted:
            undelete(account)
            restored += 1
        account.name = name
        account.currency = info.currency or account.currency
        account.business_manager = manager
        account.save(update_fields=["name", "currency", "business_manager", "deleted_at", "deleted_by"])
        updated += 1
    logger.info(
        "Loaded Meta ad accounts of %s: %d created, %d updated (%d restored), %d skipped",
        manager, created, updated, restored, skipped,
    )
    return LoadResult(created=created, updated=updated, skipped=skipped, restored=restored)


def record_token_check(manager, *, error="", rejected=False, now=None):
    """Store the result of asking Meta about ``manager``'s token.

    ``rejected``: Meta refused the token itself. A passing failure (network,
    rate limit) keeps the current status, so an outage doesn't mark every
    token invalid.
    """
    if not error:
        manager.token_status = BusinessManager.TokenStatus.VALID
    elif rejected:
        manager.token_status = BusinessManager.TokenStatus.INVALID
    manager.token_error = error
    manager.token_checked_at = now or timezone.now()
    manager.save(update_fields=["token_status", "token_error", "token_checked_at"])
