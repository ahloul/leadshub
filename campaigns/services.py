"""Campaign builder rules and the office's own accounts (SRS §3.1, FR-4.1 to FR-4.7; ROADMAP M3).

Every function takes the person acting and checks what they may do, so a
caller can't skip the rules:

- Seeing campaigns takes the client portal; anything that changes one takes
  ``run_campaigns`` (SRS §2.2: owners, and team members the owner allows,
  ROADMAP Q7). Adding the office's pages and ad accounts takes
  ``manage_connected_accounts`` (SRS §2.1: the owner controls them).
- A campaign or account outside the actor's office raises
  ``PermissionDenied`` (SRS §7.2).
- Only Draft and Needs Changes campaigns change (``Campaign.is_editable``).
- Choices are checked again here, not only in the forms: an expired or
  unpublished creative, an audience for another area, or another office's
  account is refused even when the request is forged.

The broker's campaign is a request (ROADMAP Q30). The budget caps the media
cost they see (ROADMAP Q2, ``campaigns.pricing``). Not built yet: the wallet
coverage check before Run, and the cost-per-lead and lead estimates.

Review (``reviews``, ROADMAP M4): Run opens a review task; the queue then
calls ``send_back``, or ``record_platform_campaign`` once a media buyer has
created the campaign on Meta or Google, after checking the reviewer itself.

Ad accounts (``adops``, ROADMAP M9): every campaign runs on one of the
platform's healthy ad accounts. When one is disabled, ``halt_on_account``
stops its campaigns' leads, and ``relaunch`` records the new ad set on a
healthy account (FR-6.12).
"""

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.utils import timezone
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts import selectors as account_selectors
from adops import selectors as adops_selectors
from catalog import selectors as catalog_selectors
from leadshub.emails import send_after_commit
from leadshub.jobs import enqueue

from . import selectors
from .integrations import client_for
from .integrations.base import IntegrationError
from .models import (
    AccountStatus,
    Campaign,
    CampaignPool,
    ConnectedAccount,
    Destination,
    Platform,
    PlatformCampaign,
    InvalidTransition,
    PoolStatus,
    Relaunch,
    Status,
    Step,
    TargetKind,
    TRANSITIONS,
)

VIEW_CAMPAIGNS = "accounts.access_client_portal"
RUN_CAMPAIGNS = account_selectors.RUN_CAMPAIGNS
MANAGE_ACCOUNTS = "accounts.manage_connected_accounts"


def _office_id(actor, perm):
    office_id = account_selectors.office_id_of(actor)
    if office_id is None or not actor.has_perm(perm):
        raise PermissionDenied
    return office_id


def campaigns_for(actor, **filters):
    """The actor's office's campaigns (team members without ``run_campaigns`` see them too).

    ``filters`` are those of ``selectors.office_campaigns``.
    """
    return selectors.office_campaigns(_office_id(actor, VIEW_CAMPAIGNS), **filters)


def campaign_filter_choices(actor, *, developer_id=None):
    """The developers and projects the office's campaigns name, for the list's filters."""
    office_id = _office_id(actor, VIEW_CAMPAIGNS)
    return (
        selectors.office_campaign_developers(office_id),
        selectors.office_campaign_projects(office_id, developer_id=developer_id),
    )


def campaign_for(actor, campaign_id):
    """One campaign of the actor's office, to look at."""
    campaign = selectors.office_campaign(_office_id(actor, VIEW_CAMPAIGNS), campaign_id)
    if campaign is None:
        raise PermissionDenied
    return campaign


def campaign_to_change(actor, campaign_id, *, lock=False):
    """One campaign of the actor's office that they may change now.

    ``lock`` takes a row lock until the transaction ends, for writes.
    """
    office_id = _office_id(actor, RUN_CAMPAIGNS)
    campaigns = Campaign.objects.filter(office_id=office_id, pk=campaign_id)
    if lock:
        campaigns = campaigns.select_for_update(of=("self",))
    campaign = campaigns.first()
    if campaign is None:
        raise PermissionDenied
    if not campaign.is_editable:
        raise ValidationError(
            _("This campaign can't be changed while it is %(status)s.")
            % {"status": campaign.get_status_display()},
            code="locked",
        )
    return campaign


def _drop_what_no_longer_fits(campaign):
    """After the target changes: creatives and an audience that don't fit any more."""
    fitting = selectors.choosable_creatives(campaign).values("pk")
    campaign.creatives.remove(*campaign.creatives.exclude(pk__in=fitting))
    if campaign.is_pooled and campaign.creatives.count() > 1:
        campaign.creatives.clear()  # the dark page takes one (ROADMAP Q10)
    if campaign.audience_id and not selectors.choosable_audiences(campaign).filter(
        pk=campaign.audience_id
    ).exists():
        campaign.audience = None
        campaign.save(update_fields=["audience", "updated_at"])


# Step 1: type (FR-4.1)


def start_campaign(*, actor, target_kind):
    """A new Draft for the actor's office, from step 1."""
    office_id = _office_id(actor, RUN_CAMPAIGNS)
    return Campaign.objects.create(
        office_id=office_id, created_by=actor, target_kind=TargetKind(target_kind)
    )


@transaction.atomic
def save_type(*, actor, campaign_id, target_kind):
    """Switch between a specific and a general campaign.

    Going general keeps the project's developer and area as two of the
    general campaign's filters; going specific needs a project again.
    """
    campaign = campaign_to_change(actor, campaign_id, lock=True)
    target_kind = TargetKind(target_kind)
    if target_kind != campaign.target_kind:
        campaign.target_kind = target_kind
        campaign.project = None
        campaign.save(update_fields=["target_kind", "project", "updated_at"])
        _drop_what_no_longer_fits(campaign)
    return campaign


# Step 2: target, channel and destination (FR-4.1, FR-4.3, FR-4.4)


def _active(queryset, item, message):
    if item is not None and not queryset.filter(pk=item.pk).exists():
        raise ValidationError(message, code="inactive")
    return item


@transaction.atomic
def save_target(
    *,
    actor,
    campaign_id,
    channel,
    destination,
    project=None,
    developer=None,
    area=None,
    unit_type=None,
    connected_account=None,
    accept_area_leads=False,
    accept_developer_leads=False,
):
    """What to advertise, on which channel, under whose page. Drops choices that no longer fit."""
    campaign = campaign_to_change(actor, campaign_id, lock=True)
    _active(catalog_selectors.projects(), project, _("Choose a project from the list."))
    _active(catalog_selectors.developers(), developer, _("Choose a developer from the list."))
    _active(catalog_selectors.areas(), area, _("Choose an area from the list."))
    _active(catalog_selectors.unit_types(), unit_type, _("Choose a unit type from the list."))
    if campaign.target_kind == TargetKind.PROJECT:
        # A project brings its own developer and area.
        developer = project.developer if project else None
        area = project.area if project else None
        unit_type = None
    else:
        project = None
    if destination != Destination.OWN_ACCOUNT:
        connected_account = None
    elif connected_account is not None and connected_account.office_id != campaign.office_id:
        raise PermissionDenied
    campaign.project, campaign.developer, campaign.area, campaign.unit_type = (
        project, developer, area, unit_type,
    )
    campaign.channel = channel
    campaign.destination = destination
    campaign.connected_account = connected_account
    campaign.accept_area_leads = bool(accept_area_leads)
    campaign.accept_developer_leads = bool(accept_developer_leads)
    errors = campaign.target_errors()
    if errors:
        raise ValidationError(errors, code="target")
    campaign.save(
        update_fields=[
            "project", "developer", "area", "unit_type", "channel", "destination",
            "connected_account", "accept_area_leads", "accept_developer_leads", "updated_at",
        ]
    )
    _drop_what_no_longer_fits(campaign)
    return campaign


# Step 3: creatives (FR-4.2, FR-5.7)


@transaction.atomic
def choose_creative(*, actor, campaign_id, creative_id):
    """Add a creative; on the dark page it replaces the one chosen before."""
    campaign = campaign_to_change(actor, campaign_id, lock=True)
    creative = selectors.choosable_creatives(campaign).filter(pk=creative_id).first()
    if creative is None:
        raise ValidationError(
            _("This creative can't be used for this campaign. Its offer may have ended."),
            code="creative",
        )
    if campaign.is_pooled:
        campaign.creatives.set([creative])
    else:
        campaign.creatives.add(creative)
    campaign.save(update_fields=["updated_at"])
    return campaign


@transaction.atomic
def remove_creative(*, actor, campaign_id, creative_id):
    campaign = campaign_to_change(actor, campaign_id, lock=True)
    campaign.creatives.remove(*campaign.creatives.filter(pk=creative_id))
    campaign.save(update_fields=["updated_at"])
    return campaign


# Step 4: audience and goal (FR-4.5)


@transaction.atomic
def save_audience(*, actor, campaign_id, audience, goal):
    campaign = campaign_to_change(actor, campaign_id, lock=True)
    if audience is None or not selectors.choosable_audiences(campaign).filter(pk=audience.pk).exists():
        raise ValidationError(_("Choose one of the audiences listed."), code="audience")
    campaign.audience = audience
    campaign.goal = goal
    campaign.save(update_fields=["audience", "goal", "updated_at"])
    return campaign


# Step 5: budget and schedule (FR-4.6)


def budget_errors(*, budget_kind, budget_usd, starts_on, ends_on, today=None):
    """What's wrong with a budget and schedule: {field: message}. Shared with the form."""
    today = today or timezone.localdate()
    errors = {}
    if budget_usd is not None and budget_usd < 1:
        errors["budget_usd"] = _("The budget must be at least 1 USD.")
    if starts_on is not None and starts_on < today:
        errors["starts_on"] = _("The start date can't be in the past.")
    if budget_kind == "lifetime" and ends_on is None:
        errors["ends_on"] = _("A total budget needs an end date.")
    elif starts_on and ends_on and ends_on < starts_on:
        errors["ends_on"] = _("The end date must be on or after the start date.")
    return errors


@transaction.atomic
def save_budget(*, actor, campaign_id, budget_kind, budget_usd, starts_on, ends_on=None):
    campaign = campaign_to_change(actor, campaign_id, lock=True)
    errors = budget_errors(
        budget_kind=budget_kind, budget_usd=budget_usd, starts_on=starts_on, ends_on=ends_on
    )
    if errors:
        raise ValidationError(errors)
    campaign.budget_kind = budget_kind
    campaign.budget_usd = budget_usd
    campaign.starts_on = starts_on
    campaign.ends_on = ends_on
    campaign.save(update_fields=["budget_kind", "budget_usd", "starts_on", "ends_on", "updated_at"])
    return campaign


# Run and discard (SRS §3.1)


def run_errors(campaign, *, today=None):
    """Why ``campaign`` can't be sent to review yet (empty list if it can)."""
    errors = [
        _("Complete the %(step)s step.") % {"step": Step(step).label}
        for step in campaign.missing_steps()
    ]
    choosable = selectors.choosable_creatives(campaign, today).values("pk")
    if campaign.creatives.exclude(pk__in=choosable).exists():
        errors.append(
            _("A chosen creative can no longer be used (its offer may have ended). Choose another.")
        )
    if campaign.audience_id and not selectors.choosable_audiences(campaign).filter(
        pk=campaign.audience_id
    ).exists():
        errors.append(_("The chosen audience is no longer offered. Choose another."))
    if campaign.starts_on and campaign.starts_on < (today or timezone.localdate()):
        errors.append(_("The start date has passed. Choose a new one."))
    return errors


@transaction.atomic
def run_campaign(*, actor, campaign_id):
    """Run: send the campaign to the review queue (Draft or Needs Changes → AI Building).

    ROADMAP Q2 and Q9: the wallet coverage check goes here once the business
    says what the daily budget caps.
    """
    from reviews import services as review_services  # reviews builds on campaigns

    campaign = campaign_to_change(actor, campaign_id, lock=True)
    errors = run_errors(campaign)
    if errors:
        raise ValidationError(errors, code="incomplete")
    campaign.submit()
    review_services.open_campaign_task(campaign)
    return campaign


@transaction.atomic
def discard_draft(*, actor, campaign_id):
    """Delete a Draft. A campaign that was ever sent to review is kept."""
    campaign = campaign_to_change(actor, campaign_id, lock=True)
    if campaign.status != Status.DRAFT:
        raise ValidationError(_("Only a draft can be discarded."), code="not_draft")
    code = campaign.code
    campaign.delete()
    return code


# The office's own pages and ad accounts (FR-4.4, ROADMAP Q11)


def accounts_for(actor):
    return selectors.office_accounts(_office_id(actor, MANAGE_ACCOUNTS))


def normalize_handle(platform, handle):
    """``@handle`` for Instagram and Facebook; ``123-456-7890`` for a Google Ads customer ID."""
    handle = "".join(handle.split())
    if Platform(platform) == Platform.GOOGLE:
        digits = "".join(ch for ch in handle if ch.isdigit())
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}" if len(digits) == 10 else handle
    return "@" + handle.lstrip("@") if handle.strip("@") else ""


def add_account(*, actor, platform, handle):
    """Add one of the office's accounts by hand. It waits for a check until staff verify it."""
    office_id = _office_id(actor, MANAGE_ACCOUNTS)
    account = ConnectedAccount(
        office_id=office_id,
        platform=Platform(platform),
        handle=normalize_handle(platform, handle),
        added_by=actor,
    )
    # Uniqueness is checked just below, so a removed account can come back.
    account.full_clean(validate_unique=False, validate_constraints=False)
    if ConnectedAccount.objects.filter(
        office_id=office_id, platform=account.platform, handle__iexact=account.handle
    ).exclude(status=AccountStatus.DISCONNECTED).exists():
        raise ValidationError({"handle": _("This account is already on your list.")})
    existing = ConnectedAccount.objects.filter(
        office_id=office_id, platform=account.platform, handle__iexact=account.handle
    ).first()
    if existing is not None:  # added back after being removed
        existing.status = AccountStatus.UNVERIFIED
        existing.added_by = actor
        existing.save(update_fields=["status", "added_by", "updated_at"])
        return existing
    account.save()
    return account


@transaction.atomic
def remove_account(*, actor, account_id):
    """Take an account off the list. One that campaigns used is kept, marked disconnected."""
    office_id = _office_id(actor, MANAGE_ACCOUNTS)
    account = ConnectedAccount.objects.filter(office_id=office_id, pk=account_id).first()
    if account is None:
        raise PermissionDenied
    in_use = account.campaigns.filter(status__in=[Status.AI_BUILDING, Status.LIVE]).exists()
    if in_use:
        raise ValidationError(
            _("A campaign in review or live uses this account. Wait until it ends."), code="in_use"
        )
    try:
        with transaction.atomic():
            account.delete()
    except ProtectedError:
        account.status = AccountStatus.DISCONNECTED
        account.save(update_fields=["status", "updated_at"])
    return account


# After review (SRS §4.1; ROADMAP M4). ``reviews.services`` checks the
# reviewer before calling these.


@transaction.atomic
def send_back(campaign_id, reasons):
    """Review asked for changes: AI Building → Needs Changes, and the office is told (ROADMAP Q20)."""
    campaign = Campaign.objects.select_for_update().select_related("office").get(pk=campaign_id)
    campaign.request_changes(reasons)
    _tell_office_changes_needed(campaign)
    return campaign


def _usable_account(channel, ad_account_id):
    # Locked: a campaign and a delete of its account can't both go through (§4.2).
    account = adops_selectors.lock_usable_account(channel, ad_account_id)
    if account is None:
        raise ValidationError({"ad_account": _("Choose a healthy ad account from the list.")})
    return account


@transaction.atomic
def record_platform_campaign(
    campaign_id,
    *,
    created_by,
    ad_account_id=None,
    external_id="",
    network_campaign_id="",
    pool_id=None,
    now=None,
):
    """A media buyer created the request's campaign on Meta or Google: record it, and the request goes Live.

    ROADMAP Q30 (decided 2026-12-12) and Q12 (CONFIRM). The record keeps the
    ad spend cap (the budget ÷ 1.16, ROADMAP Q2) the buyer set on the network.
    Lead routing (M7) finds the campaign by ``external_id``.

    ``ad_account_id`` is one of the platform's healthy ad accounts on the
    request's channel (``adops``, FR-6.10).

    A poolable request (``Campaign.poolable``, FR-7.1) either joins the
    matching active pool ``pool_id`` (its ad set and ad account are the
    pool's) or, without one, opens a new pool on the ad set ``external_id``.
    Leads that waited in staging for this ID are routed again once the
    transaction commits.
    """
    now = now or timezone.now()
    campaign = Campaign.objects.select_for_update().get(pk=campaign_id)
    pool = None
    if pool_id:
        if not campaign.poolable:
            raise ValidationError({"pool": _("Only a dark-page Meta campaign joins a pool.")})
        pool = (
            selectors.matching_pools(campaign).select_for_update(of=("self",)).filter(pk=pool_id).first()
        )
        if pool is None:
            raise ValidationError(
                {"pool": _("This pool is not active, or it doesn't match the request. Choose another.")}
            )
        external_id, account = pool.external_id, pool.ad_account
    else:
        account = _usable_account(campaign.channel, ad_account_id)
        if selectors.routing_id_taken(campaign.channel, external_id):
            raise ValidationError(
                {"external_id": _("Another campaign already has this ID. Check it in Ads Manager.")}
            )
    if pool is None and campaign.poolable:
        key = selectors.pool_key(campaign)
        if key is None:
            raise ValidationError(
                {"pool": _("A pooled campaign needs exactly one creative and an audience.")}
            )
        pool = CampaignPool.objects.create(
            channel=campaign.channel,
            external_id=external_id,
            ad_account=account,
            created_by=created_by,
            created_at=now,
            **key,
        )
    record = PlatformCampaign.objects.create(
        request=campaign,
        channel=campaign.channel,
        ad_account=account,
        external_id=external_id,
        network_campaign_id=network_campaign_id,
        pool=pool,
        budget_kind=campaign.budget_kind,
        budget_cap_usd=campaign.platform_budget_usd,
        created_by=created_by,
        created_at=now,
    )
    campaign.go_live()
    channel = campaign.channel
    transaction.on_commit(lambda: enqueue("leads.tasks.route_waiting", channel, external_id))
    return record


# Ad accounts (SRS §4.2, FR-6.12; ROADMAP M9). ``adops.services`` checks the
# person acting before calling these.


@transaction.atomic
def halt_on_account(account_id, now=None):
    """An ad account was disabled: halt what runs on it, so its leads wait in staging (FR-6.12).

    Returns what needs a relaunch, one entry per ad set:
    ``[{"campaign_id": request id, "pool_id": pool id or None}]``. A pool is
    one entry, filed under its oldest running member. The requests' own
    status doesn't change: the broker sees no difference (ROADMAP Q24).
    """
    now = now or timezone.now()
    records, pools = selectors.running_on_account(account_id)
    halted = []
    for record in records:
        PlatformCampaign.objects.filter(pk=record.pk, halted_at__isnull=True).update(halted_at=now)
        halted.append({"campaign_id": record.request_id, "pool_id": None})
    for pool in pools:
        CampaignPool.objects.filter(pk=pool.pk, halted_at__isnull=True).update(halted_at=now)
        PlatformCampaign.objects.filter(pool=pool, halted_at__isnull=True).update(halted_at=now)
        halted.append({"campaign_id": selectors.pool_lead_request(pool.pk), "pool_id": pool.pk})
    return halted


@transaction.atomic
def relaunch(
    *,
    created_by,
    campaign_id=None,
    pool_id=None,
    ad_account_id=None,
    external_id="",
    network_campaign_id="",
    now=None,
):
    """A media buyer recreated a halted campaign or pool on a healthy account: record the new ad set (FR-6.12).

    The old routing ID and account are kept in a ``Relaunch`` row, so leads
    that waited for the old ID, or still arrive for it, go to the relaunched
    campaign. Both IDs are routed again once the transaction commits.
    ``reviews.services.relaunch`` checks the reviewer before calling this.
    """
    now = now or timezone.now()
    if pool_id:
        target = CampaignPool.objects.select_for_update().filter(pk=pool_id).first()
    else:
        target = PlatformCampaign.objects.select_for_update().filter(request_id=campaign_id).first()
    if target is None or not target.is_halted:
        raise ValidationError(_("This campaign isn't waiting for a relaunch."), code="state")
    account = _usable_account(target.channel, ad_account_id)
    if account.pk == target.ad_account_id:
        raise ValidationError({"ad_account": _("Choose another account: this one was disabled.")})
    if external_id == target.external_id or selectors.routing_id_taken(target.channel, external_id):
        raise ValidationError(
            {"external_id": _("Another campaign already has this ID. Check it in Ads Manager.")}
        )
    old_id = target.external_id
    is_pool = isinstance(target, CampaignPool)
    members = list(PlatformCampaign.objects.filter(pool=target)) if is_pool else [target]
    Relaunch.objects.create(
        platform_campaign=None if is_pool else target,
        pool=target if is_pool else None,
        channel=target.channel,
        old_external_id=old_id,
        old_network_campaign_id=members[0].network_campaign_id if members else "",
        old_ad_account_id=target.ad_account_id,
        new_external_id=external_id,
        new_network_campaign_id=network_campaign_id,
        new_ad_account=account,
        relaunched_by=created_by,
        relaunched_at=now,
    )
    target.external_id = external_id
    target.ad_account = account
    target.halted_at = None
    if is_pool:
        target.save(update_fields=["external_id", "ad_account", "halted_at"])
    for member in members:
        member.external_id = external_id
        member.ad_account = account
        member.network_campaign_id = network_campaign_id
        member.halted_at = None
        member.save(update_fields=["external_id", "ad_account", "network_campaign_id", "halted_at"])
    channel = target.channel
    for routing_id in (old_id, external_id):
        transaction.on_commit(
            lambda routing_id=routing_id: enqueue("leads.tasks.route_waiting", channel, routing_id)
        )
    return target


# Staff pause, resume and end a running campaign on the network (owner,
# 2026-12-16; no SRS ID yet). Each is the client's call and the request's move.
MANAGE_LIVE_CAMPAIGNS = "accounts.manage_live_campaigns"
SWITCHES = {
    "pause": ("pause", "pause"),
    "resume": ("resume", "unpause"),
    "end": ("end", "end"),
}


def switch_delivery(*, actor, platform_campaign_id, change):
    """Pause, resume or end a campaign on its network, then move its request to match.

    ``change`` is ``"pause"`` (Live → Paused), ``"resume"`` (Paused → Live)
    or ``"end"`` (Live or Paused → Ended; ARCHIVED on Meta). Needs
    ``manage_live_campaigns`` (Platform Admin, Media Buying Lead).

    The network goes first: if it refuses, the request keeps its status and
    the reason is raised as a ``ValidationError``. Refused without calling
    the network: a pool member (pools are switched as pools), a halted
    campaign (it waits for a relaunch), and a campaign LeadsHub didn't build
    there (staff switch it on the network themselves).

    The network call runs outside any transaction, so its error is kept on
    the build (``ad_channels.build``); the move is a conditional UPDATE, so a
    change made meanwhile is refused rather than overwritten.
    """
    if not actor.has_perm(MANAGE_LIVE_CAMPAIGNS):
        raise PermissionDenied
    if change not in SWITCHES:
        raise ValidationError(_("Choose pause, resume or end."), code="invalid")
    client_method, move = SWITCHES[change]
    record = PlatformCampaign.objects.select_related("request").get(pk=platform_campaign_id)
    campaign = record.request
    if record.pool_id:
        raise ValidationError(_("This campaign shares a pool's ad set. Pause or end the pool instead."),
                              code="pooled")
    if record.is_halted:
        raise ValidationError(_("Its ad account was disabled. Relaunch it on a healthy account first."),
                              code="halted")
    if campaign.status not in TRANSITIONS[move][0]:
        raise ValidationError(
            _("A campaign that is %(status)s can't do that.") % {"status": campaign.get_status_display()},
            code="invalid_transition",
        )
    client = client_for(record.channel)
    if not client.can_switch(campaign):
        raise ValidationError(
            _("LeadsHub didn't build this campaign on the network, so it can't switch it. "
              "Change it in the network's ads manager."),
            code="not_built",
        )
    try:
        getattr(client, client_method)(campaign)
    except IntegrationError as error:
        raise ValidationError(str(error), code="network") from None
    getattr(campaign, move)()
    return campaign


# What a pool switch does to the pool: from which statuses, to which.
POOL_SWITCHES = {
    "pause": ({PoolStatus.ACTIVE}, PoolStatus.PAUSED),
    "resume": ({PoolStatus.PAUSED}, PoolStatus.ACTIVE),
    "end": ({PoolStatus.ACTIVE, PoolStatus.PAUSED}, PoolStatus.TERMINATED),
}


def switch_pool(*, actor, pool_id, change):
    """Pause, resume or end a pool on its network, then the pool and every member request (owner, 2026-12-16).

    The members share one ad set, so the network switch reaches all of them:
    each request in the move's sources moves (Live ⇄ Paused, or to Ended);
    the rest keep their status. The pool moves too (Paused takes no new
    members, Terminated none ever, FR-7.3). Needs ``manage_live_campaigns``.

    Refused without calling the network: a halted pool, a status the move
    doesn't start from, and a pool whose ad set LeadsHub didn't build. Returns
    the pool and the requests that moved.
    """
    if not actor.has_perm(MANAGE_LIVE_CAMPAIGNS):
        raise PermissionDenied
    if change not in SWITCHES:
        raise ValidationError(_("Choose pause, resume or end."), code="invalid")
    client_method, move = SWITCHES[change]
    sources, target = POOL_SWITCHES[change]
    pool = CampaignPool.objects.get(pk=pool_id)
    if pool.is_halted:
        raise ValidationError(_("Its ad account was disabled. Relaunch it on a healthy account first."),
                              code="halted")
    if pool.status not in sources:
        raise ValidationError(
            _("A pool that is %(status)s can't do that.") % {"status": pool.get_status_display()},
            code="invalid_transition",
        )
    client = client_for(pool.channel)
    built = client.built_campaign(pool.external_id)
    if built is None or not client.can_switch(built):
        raise ValidationError(
            _("LeadsHub didn't build this pool's ad set on the network, so it can't switch it. "
              "Change it in the network's ads manager."),
            code="not_built",
        )
    try:
        getattr(client, client_method)(built)
    except IntegrationError as error:
        raise ValidationError(str(error), code="network") from None
    moved = []
    with transaction.atomic():
        pool = CampaignPool.objects.select_for_update().get(pk=pool.pk)
        pool.status = target
        pool.save(update_fields=["status"])
        for record in pool.members.select_related("request").order_by("pk"):
            campaign = record.request
            if campaign.status not in TRANSITIONS[move][0]:
                continue
            try:
                getattr(campaign, move)()
            except InvalidTransition:
                continue  # Changed meanwhile: its new status stands.
            moved.append(campaign)
    return pool, moved


POOL_STATUS_CHANGES = {
    PoolStatus.ACTIVE: {PoolStatus.PAUSED, PoolStatus.TERMINATED},
    PoolStatus.PAUSED: {PoolStatus.ACTIVE, PoolStatus.TERMINATED},
    PoolStatus.TERMINATED: set(),
}


@transaction.atomic
def set_pool_status(actor, pool_id, status):
    """Pause, reopen or end a pool (FR-7.3). A terminated pool takes no new members.

    Needs ``campaigns.change_campaignpool`` (Platform Admin, Media Buying
    Lead). Members already in it keep receiving the ad set's leads.
    """
    if not actor.has_perm("campaigns.change_campaignpool"):
        raise PermissionDenied
    pool = CampaignPool.objects.select_for_update().get(pk=pool_id)
    if status not in POOL_STATUS_CHANGES.get(pool.status, set()):
        raise ValidationError(_("A pool can't move from %(old)s to %(new)s.") % {
            "old": pool.get_status_display(),
            "new": PoolStatus(status).label if status in PoolStatus.values else status,
        })
    pool.status = status
    pool.save(update_fields=["status"])
    return pool


def _tell_office_changes_needed(campaign):
    """Email the office's people who can run campaigns, in the office's language."""
    recipients = list(
        account_selectors.office_people_with(campaign.office_id, RUN_CAMPAIGNS).values_list(
            "email", flat=True
        )
    )
    if not recipients:
        return
    language = account_selectors.office_language(campaign.office_id, settings.LANGUAGE_CODE)
    with translation.override(language):
        link = settings.SITE_BASE_URL + reverse("campaign", args=[campaign.pk])
        target = campaign.target_label
    context = {
        "code": campaign.code,
        "target": target,
        "reasons": campaign.change_reasons,
        "link": link,
        "details": [
            (gettext_lazy("Campaign request"), f"{campaign.code} {target}"),
            (gettext_lazy("Office"), campaign.office.company_name),
        ],
    }
    send_after_commit("campaigns/email/changes_needed", context, recipients, language=language)
