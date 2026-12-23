"""Connecting Business Managers and checking their tokens (US-META-01, FR-6.10).

Called from the adops admin: the Facebook Login callback and the Recheck
token action. Every Meta call happens here; ``adops.services`` stores the
result on ``adops.BusinessManager``. Ad accounts come from two places only:
staff type one in, or Connect/Reconnect with Facebook loads every account of
the business (``load_ad_accounts``, decided 2026-12-15). Nothing runs on a
schedule. Connect/Reconnect also subscribes the business's Pages to the
app's ``leadgen`` webhook (``subscribe_pages``, SRS §4.3), so their leads
reach LeadsHub.
"""

from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from django.views.decorators.debug import sensitive_variables

from adops import services as adops_services

from . import client as _client
from .client import MetaClient, MetaError


class SyncError(Exception):
    """Reading from Meta failed. The message is safe to show."""


class ConnectError(Exception):
    """Connecting a Business Manager failed. The message is safe to show."""


def client_for(token: str) -> MetaClient:
    """The Meta client for a token. Tests replace this with a fake."""
    return MetaClient(token)


@sensitive_variables("code")
def exchange_code(code: str, redirect_uri: str) -> str:
    """The system-user token for a login code. Tests replace this with a fake."""
    return _client.exchange_code(code, redirect_uri)


@sensitive_variables("code", "token")
def connect_business(
    code: str,
    redirect_uri: str,
    *,
    expected=None,
    may_replace=lambda bm: True,
):
    """Save the Business Manager a Facebook Login for Business code grants (FR-6.10).

    Creates it, or replaces the token of the one with the same Meta business
    ID. ``expected`` is the Business Manager being reconnected: the login
    must be for that same business. ``may_replace(bm)`` says whether the
    caller may replace an existing Business Manager's token (the admin's
    change permission), so adding can't be used to overwrite one. Every Meta
    call happens before any write, so a failure saves nothing.
    """
    try:
        token = exchange_code(code, redirect_uri)
        meta = client_for(token)
        business_id, name = meta.business_for_token()
        if expected is not None and business_id != expected.external_id:
            raise ConnectError(
                _("You picked a different business than %(bm)s. Nothing was changed.") % {"bm": expected}
            )
        meta.check_access(business_id)
    except MetaError as error:
        if not error.token_rejected:  # Network, outage or rate limit: not a refusal.
            raise ConnectError(str(error)) from None
        raise ConnectError(_("Meta refused the connection: %(reason)s") % {"reason": error}) from None

    try:
        return adops_services.store_meta_token(
            business_id=business_id, name=name, token=token, expected=expected, may_replace=may_replace
        )
    except ValidationError as error:
        raise ConnectError(" ".join(error.messages)) from None


def load_ad_accounts(bm) -> "adops_services.LoadResult":
    """Load the ad accounts Meta lists for the connected ``bm`` into adops (US-META-01, FR-6.10).

    Called right after Connect/Reconnect with Facebook. Raises ``SyncError``
    with Meta's message when Meta fails; a token Meta refuses is marked
    invalid. The stored token is kept either way.
    """
    try:
        accounts = client_for(bm.get_token()).list_ad_accounts(bm.external_id)
    except MetaError as error:
        if error.token_invalid:
            adops_services.record_token_check(bm, error=str(error), rejected=True)
        raise SyncError(str(error)) from None
    return adops_services.load_meta_ad_accounts(bm, accounts)


@dataclass(frozen=True)
class SubscribeResult:
    """What ``subscribe_pages`` did: how many Pages now send leads, and each that failed."""

    subscribed: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)  # (Page name, Meta's error)


def subscribe_pages(bm) -> SubscribeResult:
    """Subscribe every Page ``bm`` can use to the app's ``leadgen`` webhook (SRS §4.3, US-META-01).

    Called right after Connect/Reconnect with Facebook. A Page Meta refuses is
    reported with Meta's full error and the rest still subscribe. Raises
    ``SyncError`` when the Pages can't be listed; a token Meta refuses is
    marked invalid. Nothing is stored: "Build on Meta" asks Meta again.
    """
    meta = client_for(bm.get_token())
    try:
        pages = meta.list_pages(bm.external_id)
    except MetaError as error:
        if error.token_invalid:
            adops_services.record_token_check(bm, error=str(error), rejected=True)
        raise SyncError(str(error)) from None
    subscribed, failed = 0, []
    for page in pages:
        try:
            meta.subscribe_page(page.id)
        except MetaError as error:
            failed.append((page.name or page.id, str(error)))
        else:
            subscribed += 1
    return SubscribeResult(subscribed=subscribed, failed=failed)


@dataclass(frozen=True)
class PageStatus:
    """A Page the business can use, as Meta reports it now (the admin's "Next steps" panel)."""

    id: str
    name: str
    owned: bool  # False: another business (a broker) shared it
    subscribed: bool | None  # None when Meta couldn't say; ``error`` then says why
    error: str = ""


def page_statuses(bm) -> list[PageStatus]:
    """Every Page ``bm`` can use and whether it sends this app its leads, live from Meta (SRS §4.3).

    Raises ``SyncError`` when the Pages can't be listed; a token Meta refuses
    is marked invalid. A Page Meta won't answer about gets ``subscribed=None``
    and Meta's full error.
    """
    meta = client_for(bm.get_token())
    try:
        pages = meta.list_pages(bm.external_id)
    except MetaError as error:
        if error.token_invalid:
            adops_services.record_token_check(bm, error=str(error), rejected=True)
        raise SyncError(str(error)) from None
    statuses = []
    for page in pages:
        try:
            subscribed, reason = meta.page_subscribed(page.id), ""
        except MetaError as error:
            subscribed, reason = None, str(error)
        statuses.append(PageStatus(page.id, page.name or page.id, page.owned, subscribed, reason))
    return statuses


@sensitive_variables("token")
def check_token(business_id: str, token: str) -> str | None:
    """Meta's reason the token can't run this business, or None if it can (criterion 2)."""
    try:
        client_for(token).check_access(business_id)
    except MetaError as error:
        return str(error)
    return None


def recheck_token(bm) -> None:
    """Recheck an ``adops.BusinessManager``'s stored token and record the result.

    A passing failure (network, rate limit) is recorded but keeps the
    current status, so a Meta outage doesn't pull every account from launch.
    A manager without a token (typed in by hand) is left alone.
    """
    if not bm.token_ciphertext:
        return
    try:
        client_for(bm.get_token()).check_access(bm.external_id)
    except MetaError as error:
        adops_services.record_token_check(bm, error=str(error), rejected=error.token_rejected)
    else:
        adops_services.record_token_check(bm)


def describe_ad_account(bm, external_id: str):
    """Meta's details of ``external_id`` (``act_…``) in Business Manager ``bm``, as ``AdAccountInfo``.

    Used when staff add a Meta ad account under a Business Manager connected
    with Facebook Login (decided 2026-12-14). Raises
    ``SyncError`` with a message staff can act on when the manager isn't
    connected, Meta fails, or the account isn't one of the manager's
    (owned or shared). A token Meta refuses is marked invalid.
    """
    if not bm.has_valid_token:
        raise SyncError(_("Reconnect %(bm)s with Facebook first, so Meta can confirm the ad account.") % {"bm": bm})
    try:
        accounts = client_for(bm.get_token()).list_ad_accounts(bm.external_id)
    except MetaError as error:
        if error.token_rejected:
            adops_services.record_token_check(bm, error=str(error), rejected=True)
        raise SyncError(str(error)) from None
    for info in accounts:
        if info.id == external_id:
            return info
    raise SyncError(_("%(id)s isn't an ad account of %(bm)s on Meta.") % {"id": external_id, "bm": bm})
