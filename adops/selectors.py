"""Reads of the platform's ad accounts (SRS §4.2, FR-6.10, FR-6.11; ROADMAP M9). Internal only."""

from dataclasses import dataclass

from django.db.models import Count, Q
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from campaigns import selectors as campaign_selectors
from leads import selectors as lead_selectors

from .models import AdAccount, BusinessManager, Health

# FR-6.11: at least 14 ad accounts across 3 Business Managers (Meta).
MIN_ACCOUNTS = 14
MIN_BUSINESS_MANAGERS = 3


def usable_accounts(channel):
    """Healthy accounts a new or relaunched campaign on ``channel`` may run on (never deleted ones)."""
    return AdAccount.objects.alive().filter(channel=channel, health=Health.HEALTHY).select_related(
        "business_manager"
    )


def usable_account(channel, account_id):
    """The healthy account ``account_id`` on ``channel``, or None."""
    if not str(account_id or "").isdigit():
        return None
    return usable_accounts(channel).filter(pk=int(account_id)).first()


def lock_usable_account(channel, account_id):
    """``usable_account``, with its row locked until the transaction ends (§4.2).

    Call it inside ``transaction.atomic`` just before saving what will run on
    the account: a delete in progress is waited for and then seen, and a
    delete that comes later waits and then sees what was saved.
    """
    if not str(account_id or "").isdigit():
        return None
    return usable_accounts(channel).select_for_update(of=("self",)).filter(pk=int(account_id)).first()


def account_choices(channel):
    """The healthy accounts, least loaded first, with the one to suggest marked (FR-6.11).

    The spreading rule: the account carrying the fewest running ad sets,
    then the one whose Business Manager carries the fewest, then the oldest.
    Spreading the load keeps one disabled account or manager from stopping
    many campaigns at once.
    """
    loads = campaign_selectors.account_loads(channel)
    accounts = list(usable_accounts(channel))
    manager_loads = {}
    for account in accounts:
        key = account.business_manager_id
        manager_loads[key] = manager_loads.get(key, 0) + loads.get(account.pk, 0)
    accounts.sort(
        key=lambda account: (
            loads.get(account.pk, 0),
            manager_loads.get(account.business_manager_id, 0),
            account.pk,
        )
    )
    return [
        {
            "pk": account.pk,
            "code": account.code,
            "external_id": account.external_id,
            "business_manager": account.business_manager.name if account.business_manager else "",
            "load": loads.get(account.pk, 0),
            "suggested": index == 0,
        }
        for index, account in enumerate(accounts)
    ]


def suggested_account(channel):
    """The account the spreading rule picks next, or None when no account is healthy."""
    choices = account_choices(channel)
    return choices[0] if choices else None


@dataclass(frozen=True)
class Spread:
    healthy_accounts: int
    business_managers: int
    disabled_accounts: int

    @property
    def below_minimum(self):
        """FR-6.11: fewer than 14 healthy Meta accounts or 3 Business Managers holding them."""
        return self.healthy_accounts < MIN_ACCOUNTS or self.business_managers < MIN_BUSINESS_MANAGERS

    @property
    def min_accounts(self):
        return MIN_ACCOUNTS

    @property
    def min_business_managers(self):
        return MIN_BUSINESS_MANAGERS


def spread():
    """How well the Meta accounts are spread (FR-6.11), for the queue's and the admin's warning."""
    alive = AdAccount.objects.alive().filter(channel="meta")
    healthy = alive.filter(health=Health.HEALTHY)
    return Spread(
        healthy_accounts=healthy.count(),
        business_managers=BusinessManager.objects.alive().filter(ad_accounts__in=healthy).distinct().count(),
        disabled_accounts=alive.filter(health=Health.DISABLED).count(),
    )


def account(account_id):
    return AdAccount.objects.filter(pk=account_id).select_related("business_manager").first()


def healthy_accounts_to_check():
    """Healthy accounts for the network's own health check (the integration; ROADMAP Q24)."""
    return AdAccount.objects.alive().filter(health=Health.HEALTHY).order_by("pk")


def with_running(accounts):
    """``accounts`` annotated with the running ad sets each carries (FR-6.11).

    ``running_singles`` (campaigns outside pools) plus ``running_pools``.

    The same count as ``campaigns.selectors.account_loads``, for the admin
    list: campaigns whose request still delivers and pools not terminated,
    none of them halted.
    """
    singles = Count(
        "platform_campaigns",
        filter=Q(
            platform_campaigns__pool__isnull=True,
            platform_campaigns__halted_at__isnull=True,
            platform_campaigns__request__status__in=campaign_selectors.RUNNING,
        ),
        distinct=True,
    )
    pools = Count(
        "campaign_pools",
        filter=Q(campaign_pools__halted_at__isnull=True) & ~Q(campaign_pools__status="terminated"),
        distinct=True,
    )
    return accounts.annotate(running_singles=singles, running_pools=pools)


def connected_business_managers():
    """Business Managers with a valid Facebook Login token, oldest first (US-META-01)."""
    return BusinessManager.objects.alive().filter(token_status=BusinessManager.TokenStatus.VALID).exclude(
        token_ciphertext=""
    ).order_by("created_at", "pk")


@dataclass(frozen=True)
class Running:
    """What still runs on some ad accounts, so they can't be deleted (§4.2)."""

    campaigns: int = 0
    pools: int = 0
    launches: int = 0
    relaunch_tasks: int = 0

    @property
    def any(self):
        return bool(self.campaigns or self.pools or self.launches or self.relaunch_tasks)

    def describe(self):
        """For example "2 running campaigns, 1 pool and 1 open relaunch task"."""
        parts = []
        if self.campaigns:
            parts.append(ngettext("%(count)d running campaign", "%(count)d running campaigns", self.campaigns)
                         % {"count": self.campaigns})
        if self.pools:
            parts.append(ngettext("%(count)d pool", "%(count)d pools", self.pools) % {"count": self.pools})
        if self.launches:
            parts.append(ngettext("%(count)d Meta build", "%(count)d Meta builds", self.launches)
                         % {"count": self.launches})
        if self.relaunch_tasks:
            parts.append(ngettext("%(count)d open relaunch task", "%(count)d open relaunch tasks",
                                  self.relaunch_tasks) % {"count": self.relaunch_tasks})
        if len(parts) < 2:
            return "".join(parts)
        return _("%(list)s and %(last)s") % {"list": ", ".join(parts[:-1]), "last": parts[-1]}


def running_on(account_ids):
    """``Running``, summed over ``account_ids``: campaigns and pools as the admin's column counts them,
    Meta builds that hold the account, and open relaunch tasks off it."""
    # Imported here: both apps import adops at load time.
    from ad_channels import selectors as launch_selectors
    from reviews import selectors as review_selectors

    account_ids = list(account_ids)
    counts = with_running(AdAccount.objects.filter(pk__in=account_ids)).values_list(
        "running_singles", "running_pools"
    )
    return Running(
        campaigns=sum(singles for singles, _pools in counts),
        pools=sum(pools for _singles, pools in counts),
        launches=sum(launch_selectors.live_launch_counts(account_ids).values()),
        relaunch_tasks=sum(review_selectors.open_relaunch_counts(account_ids).values()),
    )


# The Business Manager's "Next steps" (SRS §4.3): what stops each Page's
# leads from reaching LeadsHub. Meta has no API for Leads access, so the
# panel links to where a business admin allows the app (decided 2026-12-18).

BUSINESS_SETTINGS_URL = "https://business.facebook.com/settings/?business_id={business_id}"
LEAD_TESTING_URL = "https://developers.facebook.com/tools/lead-ads-testing"


@dataclass(frozen=True)
class PageStep:
    page: object  # ad_channels.meta_ads.sync.PageStatus
    leads: object  # leads.selectors.PageLeads, or None before its first lead

    @property
    def access(self):
        """``arriving``, ``blocked``, ``failing``, ``pending`` or ``none`` (no lead yet)."""
        return self.leads.state if self.leads else "none"

    @property
    def done(self):
        return self.page.subscribed is True and self.access == "arriving"


@dataclass(frozen=True)
class NextSteps:
    steps: list
    allow_url: str = ""
    test_url: str = LEAD_TESTING_URL
    error: str = ""

    @property
    def todo(self):
        return sum(1 for step in self.steps if not step.done)


def meta_next_steps(bm, pages):
    """One ``PageStep`` per Page (``PageStatus`` from Meta) with its latest lead's state."""
    leads = lead_selectors.meta_page_leads(page.id for page in pages)
    return NextSteps(
        steps=[PageStep(page=page, leads=leads.get(str(page.id))) for page in pages],
        allow_url=BUSINESS_SETTINGS_URL.format(business_id=bm.external_id),
    )
