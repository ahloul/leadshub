"""What LeadsHub needs from an ad network (docs/INTEGRATIONS.md).

Subclass ``AdPlatformClient`` once per network (``MetaClient``,
``GoogleClient``) and name the class in ``settings.AD_PLATFORM_CLIENTS``.
Each method gets LeadsHub's own objects. The broker's ``Campaign`` is a
request (ROADMAP Q30); the campaign created on the network is recorded as a
``PlatformCampaign``, whose ``external_id`` is the routing key.

Rules for implementations:

- Never send age or gender targeting (FR-5.14). The audience preset's
  ``meta_interests``, ``lookalike_source`` and ``geo_targeting`` are the
  internal targeting.
- Raise ``IntegrationError`` with a message staff can act on; callers show
  it in the back office and leave the campaign's status unchanged.
- Don't change ``Campaign.status`` here. The callers move the campaign
  through its life cycle (``Campaign.go_live()`` and so on).
"""


class IntegrationError(Exception):
    """The ad network refused or failed. The message is shown to staff."""


class AdPlatformClient:
    """One ad network. Every method here is a no-op or "not available" by default."""

    # True when ``launch`` builds the campaign on the network itself (Meta),
    # so the review page offers a build form; False when the media buyer
    # creates it by hand and types the routing id.
    builds_on_network = False

    def __init__(self, channel):
        self.channel = channel

    # Connecting an office's own accounts (the Pages page)

    def connect_url(self, *, office_id, request):
        """Where "Connect with Meta/Google" sends the owner (OAuth), or None if not available.

        The callback view the integration adds should create or update the
        office's ``ConnectedAccount`` rows with ``external_id`` set and the
        status ``verified``.
        """
        return None

    def verify_account(self, account):
        """Check an account typed by hand. True, False, or None when this client can't tell."""
        return None

    # A campaign's life on the network (called by the review queue and jobs,
    # ROADMAP M4 and M6)

    def launch(self, campaign, *, ad_account, **options):
        """Create the campaign on the network, after review approves it.

        Run it on ``ad_account`` (an ``adops.AdAccount``: use its
        ``external_id``), the healthy account the media buyer chose; the
        task page suggests one by the spreading rule (FR-6.11). Spend
        ``settings.budget_usd`` when given (the buyer may go above the
        broker's request, owner 2026-12-15), otherwise
        ``campaign.platform_budget_usd`` (the broker's budget ÷ 1.16,
        ROADMAP Q2). Return the routing id (the Meta ad set id or the Google
        Ads campaign id); the caller records it with
        ``campaigns.services.record_platform_campaign``, which makes the
        request Live. An empty string means it was set up by hand.

        A relaunch after an account was disabled (FR-6.12) is the same call
        with the new account; the caller records it with
        ``campaigns.services.relaunch``.

        ``options`` are the network's own choices from the build form. Meta:
        ``page_id`` and ``lead_form_id`` (required), ``settings`` (an
        ``ad_channels.build.LaunchSettings``, default the platform cap and the
        broker's values) and ``launched_by``.
        """
        return ""

    def can_switch(self, campaign):
        """Whether ``pause``, ``resume`` and ``end`` really reach the network for ``campaign``.

        False by default and for a campaign set up by hand on the network:
        staff then switch it there themselves, and LeadsHub doesn't claim it
        did (``campaigns.services.switch_delivery``).
        """
        return False

    def built_campaign(self, external_id):
        """The request whose LeadsHub build made this ad set, or None (hand-made, or not this network).

        A pool's ad set came from its first member's build; switching that
        build switches the whole pool (``campaigns.services.switch_pool``).
        """
        return None

    def pause(self, campaign):
        """Stop delivery (the wallet ran low, or the broker or staff paused it)."""

    def resume(self, campaign):
        """Start delivery again."""

    def end(self, campaign):
        """Stop for good (the schedule is complete)."""

    # The platform's ad accounts (ROADMAP M9; called by adops.services.check_health)

    def account_health(self, account):
        """Whether the network still lets ``account`` (an ``adops.AdAccount``) run ads.

        Return ``"healthy"`` or ``"disabled"``, or None when this client can't
        tell. A scheduled job asks every few minutes about each healthy
        account; ``"disabled"`` halts its campaigns and opens their relaunch
        tasks, as when staff mark it in the admin (FR-6.12). Meta: the ad
        account's ``account_status`` (1 is active; 2, disabled, and the other
        closed states mean disabled). Raise ``IntegrationError`` when the
        network fails; the account is then left as it is.
        """
        return None

    # Leads (ROADMAP M7; called by leads.services.process)

    def fetch_lead(self, lead_id):
        """The network's details for one lead, as the network returns them.

        Meta: the JSON of ``GET /{leadgen_id}`` (SRS §6.1), with ``adset_id``
        and ``field_data``; ``leads.parsers.meta_details`` reads it. Google
        sends everything in its webhook, so it is never asked. Raise
        ``IntegrationError`` when the network fails: the lead stays stored
        and the task is tried again.
        """
        raise IntegrationError(
            "Fetching leads from %s is not connected yet (settings.AD_PLATFORM_CLIENTS)." % self.channel
        )
