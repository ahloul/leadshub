# Meta and Google integration: where it plugs in

This is for the developer connecting LeadsHub to the Meta Marketing API
(Facebook and Instagram) and Google Ads. The campaign builder, the office's
own accounts, pools, the lead webhooks, routing and the CRM are built; no
call to Meta or Google exists yet. The client contract is in `campaigns/`;
leads are in `leads/`.

**Start with [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md):** the steps to
connect lead intake (code, secrets, webhook subscriptions, testing and
troubleshooting). This file is the reference.

## What exists today

| Piece | Where | State now |
|---|---|---|
| Channel per campaign: `meta` or `google` | `Campaign.channel` | Chosen by the broker in the builder (Target step) |
| Where the ads appear: platform dark page, platform landing page, or the office's own account | `Campaign.destination`, `Campaign.connected_account` | Chosen in the builder. The dark page is Meta only and is the only pooled destination (FR-7.1) |
| The office's own Instagram accounts, Facebook pages and Google Ads accounts | `ConnectedAccount` (`platform`, `handle`, `status`, `external_id`) | Typed by the owner on `/portal/pages/`, status `unverified`; staff mark them `verified` in the admin |
| Optimization goal | `Campaign.goal`: `lowest_cpl`, `more_leads`, `better_quality` | Chosen in the builder (Audience step) |
| Lead sharing options | `Campaign.accept_area_leads`, `accept_developer_leads` | Chosen in the builder; for lead routing (ROADMAP M7) |
| Targeting | `campaign.audience` (`catalog.AudiencePreset`): `meta_interests`, `lookalike_source`, `geo_targeting` | Kept by staff in the admin. **Never send age or gender (FR-5.14).** |
| The campaign on the network (ROADMAP Q30: the broker's `Campaign` is a request) | `PlatformCampaign` (`external_id` = the routing key, `network_campaign_id`, `ad_account_id`, `budget_cap_usd`) | Recorded by a media buyer with "Create campaign" on the task page |
| The ad spend cap | `Campaign.platform_budget_usd`: the broker's budget ÷ 1.16 (ROADMAP Q2, `campaigns/pricing.py`) | Written into the brief; never shown to brokers |
| The office's account ids | `ConnectedAccount.external_id` | Empty, for you to fill |
| Pools: dark-page requests with the same target, audience and creative on one Meta ad set (FR-7.1). The target is a project, or a general campaign's area, developer and unit type (ROADMAP Q21a) | `CampaignPool` (`external_id` = the ad set; `project`, or `area`/`developer`/`unit_type`), `PlatformCampaign.pool` | Opened or joined by a media buyer with "Create campaign"; paused or ended in the admin |
| The platform's own ad accounts and Business Managers (FR-6.10 to FR-6.12) | `adops.AdAccount` (`external_id`: `act_…` or `123-456-7890`, `health`), `adops.BusinessManager`; `PlatformCampaign.ad_account`, `CampaignPool.ad_account` | Kept by staff in the admin. "Create campaign" offers the healthy ones, least loaded first. Staff mark one disabled by hand: its campaigns halt and relaunch tasks open (ROADMAP M9, Q24) |
| One client per channel | `campaigns/integrations/` | Every channel uses `ManualClient`, which makes no calls |
| Lead webhooks | `POST /api/v1/webhooks/meta/leadgen`, `POST /api/v1/webhooks/google/leadform` (`leads/webhooks.py`) | Built: they check the network's secret, store each lead, and queue routing |
| Routing and the CRM | `leads/services.py`, `leads/routing.py` | Built: weighted draw, draw log, staging for unknown ad sets, the broker's pipeline |

## The contract: `AdPlatformClient`

`campaigns/integrations/base.py` defines what LeadsHub calls. Write one
subclass per network, for example `campaigns/integrations/meta.py` with
`MetaClient` and `google.py` with `GoogleClient`, then name them in settings:

```python
AD_PLATFORM_CLIENTS = {
    "meta": "campaigns.integrations.meta.MetaClient",
    "google": "campaigns.integrations.google.GoogleClient",
}
```

The rest of the app only calls `integrations.client_for(channel)` and these
methods:

| Method | When it's called | What it should do |
|---|---|---|
| `connect_url(office_id=, request=)` | Rendering `/portal/pages/` | Return the OAuth start URL. When it returns a URL, the page's "Connect with Meta/Google" button links to it (today it shows "soon"). |
| `verify_account(account)` | Checking an account added by hand | Return True or False, or None if it can't tell |
| `launch(campaign, *, ad_account)` | After review approves a campaign (ROADMAP M4), and for a relaunch after an account was disabled (M9) | Create it on the network on `ad_account.external_id` (the healthy account the buyer chose); return the routing id (Meta ad set id, Google Ads campaign id) |
| `can_switch(campaign)` | Before staff pause, resume or end a campaign (`campaigns.services.switch_delivery`) | True only when `pause`, `resume` and `end` really reach the network for it (Meta: LeadsHub built it and it isn't archived). False refuses the action, so LeadsHub never claims a change it didn't make |
| `built_campaign(external_id)` | Before staff switch a whole pool (`campaigns.services.switch_pool`) | The request whose LeadsHub build made this ad set, or None. A pool is switched through it; None refuses the action |
| `pause(campaign)`, `resume(campaign)`, `end(campaign)` | Staff in the admin (`switch_delivery`, owner 2026-12-16), wallet jobs and schedule end (ROADMAP M6) | Change delivery on the network |
| `account_health(account)` | Every 15 minutes, for each healthy `adops.AdAccount` (`adops.services.check_health`, a django-q2 schedule) | Return `"disabled"` when the network no longer lets the account run ads (Meta: `account_status` other than 1), `"healthy"`, or None if it can't tell. `"disabled"` does what staff do in the admin: halts its campaigns and opens relaunch tasks. Raise `IntegrationError` on failure |
| `fetch_lead(lead_id)` | Routing a Meta lead (`leads.services.process`, in the background) | Return the JSON of `GET /{leadgen_id}` as Meta sends it (SRS §6.1), with `adset_id` and `field_data`. Raise `IntegrationError` on failure: the lead stays stored and the task is retried |

Rules:

- Raise `integrations.base.IntegrationError` with a message staff can act on.
- Don't change `Campaign.status` in a client. The caller moves the campaign
  through its life cycle (`campaign.go_live()`, `pause_for_low_balance()`,
  `resume()`, `pause()`, `unpause()`, `end()`), which refuses changes the SRS
  doesn't allow.
- Keep secrets (app secret, OAuth tokens) out of the code and out of the
  page. Read the app credentials from the environment (Fly secrets in
  production), and store tokens encrypted. Adding the storage for tokens is
  part of this work: no field holds them today.

## What you add

1. **OAuth callback views** for Meta and Google. Guard them like the Pages
   page: `access_client_portal` and `manage_connected_accounts`, with the
   office from the signed-in user. On success, create or update the office's
   `ConnectedAccount` rows with `external_id` and status `verified`.
   Follow the permission checklist in AGENTS.md for each new URL.
2. **`GoogleClient`** implementing the methods above. `MetaClient` is
   built (`campaigns/integrations/meta.py`, US-META-01/02): its tokens come
   from the Business Managers connected in the admin, not from settings,
   and it is named in `AD_PLATFORM_CLIENTS` whenever `META_APP_ID` is set.
3. **The calls from the review queue** (ROADMAP M4, built in `reviews/`).
   Today a media buyer approves a task (`reviews.services.approve`, which
   writes the brief), creates the campaign by hand from the brief with the
   ad spend cap it gives, then records it with "Create campaign"
   (`reviews.services.create_campaign` →
   `campaigns.services.record_platform_campaign`, which saves a
   `PlatformCampaign` on the healthy ad account the buyer picked, and makes
   the broker's request Live). For Meta the task page also offers "Build
   on Meta" (`reviews.services.build_on_network`), shown when the client
   sets `builds_on_network`: it calls `launch(campaign, ad_account=...,
   page_id=..., lead_form_id=..., settings=...)`, which builds the campaign
   in `ad_channels/build.py` (each Meta ID saved as it comes back, so a
   failed build resumes or is discarded), then records the ad set with
   `record_platform_campaign`. If recording fails it pauses the campaign on
   Meta. Joining an existing pool stays on "Create campaign".
4. **Lead intake.** `MetaClient.fetch_lead` is built: it tries each
   connected Business Manager's token, oldest first. Everything around it:
   - The webhooks. Set the secrets in the environment (Fly secrets in
     production; `.env.example` lists them):
     - `META_APP_SECRET`: Meta signs every POST with it
       (`X-Hub-Signature-256`). The webhook refuses unsigned or wrongly
       signed bodies, and refuses everything while it's empty.
     - `META_WEBHOOK_VERIFY_TOKEN`: any string; type the same one in the
       app's webhook subscription. `GET` answers Meta's `hub.challenge`.
     - `GOOGLE_LEAD_FORM_KEY`: the key set on each Google Ads lead form's
       webhook. Google sends the whole lead, so there is nothing to fetch.
   - Subscribe the Meta app to the `leadgen` field of each Page the ads run
     from. Point Meta at `https://<host>/api/v1/webhooks/meta/leadgen` and
     Google at `https://<host>/api/v1/webhooks/google/leadform`.
   - What happens next (`leads/services.py`): each lead is stored first as
     an `InboundLead` (a repeated lead id creates nothing), then a background
     task calls `fetch_lead`, finds the campaigns behind the routing ID (the
     Meta `adset_id` or the Google `campaign_id`, matched against
     `PlatformCampaign.external_id` and `CampaignPool.external_id`), draws
     one office by daily budget, and creates the `Lead`, its history and
     the `RoutingDrawLog` in one transaction. An unknown routing ID waits
     (staff see it in the admin under "Leads waiting") and is delivered when
     a media buyer records a campaign with that ID.
   - Deducting a fee when a lead is delivered (SRS §4.3 step 4) waits for
     ROADMAP Q4.

5. **`account_health`** (ROADMAP Q24) is built on `MetaClient` for
   accounts whose Business Manager is connected; staff still mark others
   disabled in the admin. When it returns `"disabled"`, the scheduled check
   halts the account's campaigns and opens their relaunch tasks by itself. To relaunch automatically too, call
   `launch(campaign, ad_account=...)` from the relaunch task and pass the
   result to `campaigns.services.relaunch`; keep "Record relaunch" for the
   manual client.

## Testing

Tests must never call Meta or Google. Point `AD_PLATFORM_CLIENTS` at a fake
client with `override_settings`, as `campaigns.tests.FakeMetaClient` does,
and mock HTTP in the client's own tests.

For leads, `campaigns/integrations/fake.py` stands in for the Graph API
(`FakeClient.leads` holds what `GET /{leadgen_id}` returns, and
`FakeClient.health` what the network says about an ad account) and builds
§6.1 sample webhooks and lead details; `leads/tests.py` uses it end to end. To
see leads arrive without Meta in development:

```
.venv/bin/python manage.py replay_sample_leads --adset <ad set ID> --count 10
```

It stores sample webhooks with their details and routes them (development
only; it refuses to run with `DEBUG` off). Use the ad set ID of a campaign a
media buyer recorded, or any other ID to see leads wait in staging.
