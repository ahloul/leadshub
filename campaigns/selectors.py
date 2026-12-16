"""Reads of an office's campaigns and connected accounts. Always scoped to one office (SRS §7.2)."""

import re

from django.db.models import Count, Q

from catalog import selectors as catalog_selectors
from creatives import selectors as creative_selectors

from .models import (  # noqa: F401 (the choices, for views and forms)
    PLATFORM_CHANNEL,
    AccountStatus,
    Campaign,
    CampaignPool,
    Channel,
    ConnectedAccount,
    Destination,
    Goal,
    Platform,
    PlatformCampaign,
    PoolStatus,
    Relaunch,
    Status,
    TargetKind,
)


def office_campaigns(
    office_id, *, status="", channel="", goal="", developer_id=None, project_id=None, search=""
):
    """The office's campaigns, newest first, narrowed by the list's filters.

    ``search`` matches the campaign code (LH-C-0051, or just 51) and the names
    of its project, developer, area and unit type, in English or Arabic.
    """
    campaigns = (
        Campaign.objects.filter(office_id=office_id)
        .select_related("project", "developer", "area", "unit_type", "connected_account")
        .annotate(creative_count=Count("creatives"))
    )
    if status:
        campaigns = campaigns.filter(status=status)
    if channel:
        campaigns = campaigns.filter(channel=channel)
    if goal:
        campaigns = campaigns.filter(goal=goal)
    if developer_id:
        campaigns = campaigns.filter(developer_id=developer_id)
    if project_id:
        campaigns = campaigns.filter(project_id=project_id)
    if search:
        campaigns = campaigns.filter(_matching(search))
    return campaigns.order_by("-created_at", "-pk")


_SEARCHED_NAMES = ("project", "developer", "area", "unit_type")
_CODE = re.compile(r"(?:LH-?C-?)?0*(\d{1,9})", re.IGNORECASE)


def _matching(text):
    match = Q()
    for relation in _SEARCHED_NAMES:
        match |= Q(**{f"{relation}__name_en__icontains": text})
        match |= Q(**{f"{relation}__name_ar__icontains": text})
    code = _CODE.fullmatch(text.replace(" ", ""))
    if code:
        match |= Q(pk=int(code.group(1)))
    return match


def office_campaign_developers(office_id):
    """The developers the office's campaigns name, for the list's filter."""
    ids = Campaign.objects.filter(office_id=office_id, developer__isnull=False).values("developer_id")
    return catalog_selectors.developers(ids=ids, active_only=False)


def office_campaign_projects(office_id, *, developer_id=None):
    """The projects the office's campaigns advertise, optionally only ``developer_id``'s."""
    ids = Campaign.objects.filter(office_id=office_id, project__isnull=False).values("project_id")
    return catalog_selectors.projects(ids=ids, developer_id=developer_id, active_only=False)


def office_campaign(office_id, campaign_id):
    """One of the office's campaigns, or None (another office's, or none at all)."""
    return (
        Campaign.objects.filter(office_id=office_id, pk=campaign_id)
        .select_related(
            "project__developer", "project__area", "developer", "area", "unit_type", "audience",
            "connected_account",
        )
        .first()
    )


def choosable_creatives(campaign, today=None):
    """Library assets this campaign's target may use (FR-4.2, FR-5.7)."""
    return creative_selectors.for_campaign(
        project_id=campaign.project_id,
        area_id=campaign.area_id,
        developer_id=campaign.developer_id,
        unit_type_id=campaign.unit_type_id,
        today=today,
    )


def choosable_audiences(campaign):
    """Audience presets for the campaign's area, or for any area (FR-4.5)."""
    return catalog_selectors.audience_presets(area_id=campaign.area_id)


def chosen_creatives(campaign):
    return campaign.creatives.select_related("project", "area").order_by("pk")


def office_accounts(office_id, *, channel=None, usable_only=False):
    """The office's own pages and ad accounts, optionally only those for ``channel``."""
    accounts = ConnectedAccount.objects.filter(office_id=office_id)
    if channel:
        platforms = [p for p, c in PLATFORM_CHANNEL.items() if c == channel]
        accounts = accounts.filter(platform__in=platforms)
    if usable_only:
        accounts = accounts.exclude(status=AccountStatus.DISCONNECTED)
    return accounts.annotate(campaign_count=Count("campaigns")).order_by("platform", "handle")


# Pools and lead routing (FR-7.1 to FR-7.8; ROADMAP M7). Internal reads: never
# show their results to brokers.


def pool_key(campaign):
    """What a pool shares, as ``CampaignPool`` field values, or None if the request can't be pooled.

    The target is the project (FR-7.1), or for a general campaign its area,
    developer and unit type, empty ones included, so only the same target
    matches (ROADMAP Q21a). Then the audience and the one creative.
    """
    if not campaign.poolable or not campaign.audience_id:
        return None
    creative_ids = list(campaign.creatives.values_list("pk", flat=True)[:2])
    if len(creative_ids) != 1:
        return None
    if campaign.target_kind == TargetKind.PROJECT:
        if not campaign.project_id:
            return None
        target = {"project_id": campaign.project_id, "developer_id": None, "area_id": None, "unit_type_id": None}
    else:
        target = {
            "project_id": None,
            "developer_id": campaign.developer_id,
            "area_id": campaign.area_id,
            "unit_type_id": campaign.unit_type_id,
        }
        if not any(target.values()):
            return None
    return {**target, "audience_id": campaign.audience_id, "creative_id": creative_ids[0]}


def matching_pools(campaign):
    """Active pools a poolable request may join: same target, audience and creative (FR-7.1, ROADMAP Q21a).

    A halted pool (its ad account was disabled, FR-6.12) takes no one until
    it is relaunched.
    """
    key = pool_key(campaign)
    if key is None:
        return CampaignPool.objects.none()
    # An empty target field matches only pools where it is empty too.
    lookups = {}
    for name, value in key.items():
        if value is None:
            lookups[f"{name.removesuffix('_id')}__isnull"] = True
        else:
            lookups[name] = value
    return CampaignPool.objects.filter(
        channel=campaign.channel, status=PoolStatus.ACTIVE, halted_at__isnull=True, **lookups
    ).order_by("-created_at", "-pk")


def pool_choices(campaign):
    """``matching_pools`` as the task page lists them: code, ad set and member count."""
    return [
        {"pk": pool.pk, "code": pool.code, "external_id": pool.external_id, "member_count": pool.member_count}
        for pool in matching_pools(campaign).annotate(member_count=Count("members"))
    ]


def routing_id_taken(channel, routing_id):
    """Whether a pool or a campaign outside pools already uses ``routing_id``."""
    return (
        CampaignPool.objects.filter(channel=channel, external_id=routing_id).exists()
        or PlatformCampaign.objects.filter(
            channel=channel, external_id=routing_id, pool__isnull=True
        ).exists()
    )


ROUTABLE = (Status.LIVE, Status.PAUSED_LOW_BALANCE, Status.PAUSED, Status.ENDED)


def routing_candidates(channel, routing_id):
    """The campaigns a lead from ``routing_id`` may go to, and their pool if any (FR-7.7, FR-7.8).

    Returns ``(pool, records)``. Outside a pool, ``records`` is the one
    campaign with that ID. In a pool, it is the Live members; if none is Live
    (a lead can arrive after a member pauses or ends), every member, so the
    lead still reaches an office that paid for the ad set. Empty when the ID
    is unknown: the lead waits in staging (FR-7.9).

    FR-6.12: a campaign or pool whose ad account was disabled is halted, and
    its leads wait too. An ID a relaunch replaced still finds its campaign or
    pool, so those leads reach the relaunched campaign (ROADMAP M9).
    """
    pool = CampaignPool.objects.filter(channel=channel, external_id=routing_id).first()
    record = None
    if pool is None:
        record = (
            PlatformCampaign.objects.filter(channel=channel, external_id=routing_id, pool__isnull=True)
            .select_related("request")
            .first()
        )
        if record is None:
            relaunch = (
                Relaunch.objects.filter(channel=channel, old_external_id=routing_id)
                .select_related("pool", "platform_campaign__request")
                .order_by("-relaunched_at", "-pk")
                .first()
            )
            if relaunch is None:
                return None, []
            pool, record = relaunch.pool, relaunch.platform_campaign
    if pool is None:
        return None, [] if record.is_halted else [record]
    if pool.is_halted:
        return pool, []
    members = list(PlatformCampaign.objects.filter(pool=pool).select_related("request", "pool").order_by("pk"))
    live = [member for member in members if member.request.status == Status.LIVE]
    return pool, live or members


# Ad accounts (FR-6.10 to FR-6.12; ROADMAP M9). The accounts themselves are
# in the adops app; these read what runs on them.

# A request whose campaign still delivers ads: what a disabled account stops.
RUNNING = (Status.LIVE, Status.PAUSED_LOW_BALANCE, Status.PAUSED)


def account_loads(channel):
    """How many running ad sets each ad account carries: ``{ad_account_id: count}`` (FR-6.11).

    A campaign outside pools counts once; a pool counts once however many
    members it has, because they share one ad set.
    """
    loads = {}
    single = (
        PlatformCampaign.objects.filter(
            channel=channel, pool__isnull=True, halted_at__isnull=True, request__status__in=RUNNING
        )
        .values("ad_account_id")
        .annotate(count=Count("pk"))
    )
    for row in single:
        loads[row["ad_account_id"]] = loads.get(row["ad_account_id"], 0) + row["count"]
    pools = (
        CampaignPool.objects.filter(channel=channel, halted_at__isnull=True)
        .exclude(status=PoolStatus.TERMINATED)
        .values("ad_account_id")
        .annotate(count=Count("pk"))
    )
    for row in pools:
        loads[row["ad_account_id"]] = loads.get(row["ad_account_id"], 0) + row["count"]
    return loads


def running_on_account(account_id):
    """What a disabled account stops (FR-6.12): ``(campaigns outside pools, pools)``, not yet halted.

    Campaigns whose request is Live or Paused (Low Balance), and pools not
    terminated with at least one such member. Ended campaigns deliver nothing,
    so they are left alone.
    """
    records = list(
        PlatformCampaign.objects.filter(
            ad_account_id=account_id, pool__isnull=True, halted_at__isnull=True, request__status__in=RUNNING
        ).order_by("pk")
    )
    pools = list(
        CampaignPool.objects.filter(ad_account_id=account_id, halted_at__isnull=True)
        .exclude(status=PoolStatus.TERMINATED)
        .filter(members__request__status__in=RUNNING)
        .distinct()
        .order_by("pk")
    )
    return records, pools


def pool_lead_request(pool_id):
    """The request a pool's relaunch task is filed under: its oldest running member, else its oldest."""
    members = PlatformCampaign.objects.filter(pool_id=pool_id).order_by("created_at", "pk")
    member = members.filter(request__status__in=RUNNING).first() or members.first()
    return member.request_id if member else None


def halted_record(*, campaign_id=None, pool_id=None):
    """The halted campaign (by request id) or pool waiting for its relaunch, or None."""
    if pool_id:
        return CampaignPool.objects.filter(pk=pool_id, halted_at__isnull=False).first()
    return PlatformCampaign.objects.filter(request_id=campaign_id, halted_at__isnull=False).first()


def pool_members(pool_id):
    """A pool's campaigns with their requests and offices, oldest first."""
    return (
        PlatformCampaign.objects.filter(pool_id=pool_id)
        .select_related("request__office")
        .order_by("created_at", "pk")
    )


def platform_campaign_for(campaign_id):
    """The campaign created from a request, or None."""
    return PlatformCampaign.objects.filter(request_id=campaign_id).select_related("pool").first()


def batch_campaigns():
    """Campaigns an organic batch may go to: created on a network, outside pools (ROADMAP Q15)."""
    return (
        PlatformCampaign.objects.filter(pool__isnull=True, request__status__in=ROUTABLE)
        .select_related("request__office", "request__project", "request__area")
        .order_by("-created_at", "-pk")
    )


def batch_pools():
    """Pools an organic batch may go to: not terminated (ROADMAP Q15)."""
    return (
        CampaignPool.objects.exclude(status=PoolStatus.TERMINATED)
        .select_related("project", "developer", "area", "unit_type")
        .annotate(member_count=Count("members"))
        .order_by("-created_at", "-pk")
    )


def project_activity(project_ids, *, since):
    """Per project, ``{project_id: {"brokers": n, "live": n}}`` (ROADMAP Q31, the projects view).

    ``brokers``: how many offices have a campaign request on the project that
    is running (Live or either Paused) or ended since ``since``.
    ``live``: how many of its requests are Live now. Category campaigns name no
    project and aren't counted.
    """
    active = Q(status__in=RUNNING) | Q(status=Status.ENDED, updated_at__gte=since)
    rows = (
        Campaign.objects.filter(project_id__in=project_ids)
        .values("project_id")
        .annotate(
            brokers=Count("office_id", filter=active, distinct=True),
            live=Count("pk", filter=Q(status=Status.LIVE)),
        )
    )
    return {row["project_id"]: {"brokers": row["brokers"], "live": row["live"]} for row in rows}
