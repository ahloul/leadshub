"""Reads of the platform's ad accounts (SRS §4.2, FR-6.10, FR-6.11; ROADMAP M9). Internal only."""

from dataclasses import dataclass

from django.db.models import Count, Q

from campaigns import selectors as campaign_selectors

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
