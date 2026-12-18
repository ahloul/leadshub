# Connecting Meta and Google leads: step by step

This guide is for the developer connecting LeadsHub to Meta Lead Ads and
Google Ads lead forms. It explains what to build, how to configure it and
how to check it works, in order. [INTEGRATIONS.md](INTEGRATIONS.md) is the
reference: the whole client contract and the later work (OAuth, launching
campaigns from the review queue).

Requirements: SRS §6.1 (webhook and lead formats), FR-7.6 to FR-7.12
(staging, pools, the weighted draw, delivery within 60 seconds).

## 1. What is already built

Everything after "a lead arrives" is done and tested (`leads/tests.py`):

```
Meta / Google
     │  POST webhook
     ▼
leads/webhooks.py ── checks the secret, stores an InboundLead, answers 200 at once
     │  queues leads.tasks.process (django-q2, in the background)
     ▼
leads/services.process
     │  Meta only: client_for("meta").fetch_lead(leadgen_id)   ◄── YOU WRITE THIS
     │  reads the routing ID (Meta adset_id / Google campaign_id)
     ▼
campaigns.selectors.routing_candidates
     │  the PlatformCampaign or the CampaignPool with that external_id
     ▼
leads/routing.draw ── one office, chosen by daily budget, replayable
     ▼
Lead + LeadEvent + RoutingDrawLog (one transaction), pushed live to the broker's /portal/leads/
```

An unknown routing ID does not fail. The lead waits (`InboundLead.status =
unmapped`, admin: Lead routing → Leads waiting) and is delivered on its own
when a media buyer records a campaign with that ID.

**Status (2026-12-15):** tasks 1 and 2 for Meta are done.
`campaigns/integrations/meta.py` holds `MetaClient` (`fetch_lead`,
`account_health`, and `launch`/`pause`/`resume`/`end` for "Build on Meta",
US-META-02). It is named in `AD_PLATFORM_CLIENTS` whenever `META_APP_ID` is
set (`leadshub/settings.py`). Section 2 stays as the reference for how it
works.

What is left for you:

| # | Task | Meta | Google |
|---|---|---|---|
| 1 | Write `MetaClient.fetch_lead()` | Required | Not needed: the webhook carries the whole lead |
| 2 | Name the client in `AD_PLATFORM_CLIENTS` | Required | Not needed |
| 3 | Set the secrets | 3 env vars (below) | 1 env var |
| 4 | Subscribe the webhook on the network | App + each Page | Each lead form |
| 5 | Test end to end | Lead Ads Testing Tool | "Send test data" |

## 2. Write `MetaClient.fetch_lead()`

### The contract

`campaigns/integrations/base.py`:

```python
def fetch_lead(self, lead_id: str) -> dict:
    """Return the JSON of GET /{leadgen_id}. Raise IntegrationError on failure."""
```

- **Input:** the `leadgen_id` from the webhook, as a string.
- **Output:** Meta's JSON as it comes, a `dict`. Don't reshape it;
  `leads/parsers.meta_details` reads it. It needs these keys:

  ```json
  {
    "id": "900183_441",
    "created_time": "2026-11-03T10:42:00+0000",
    "ad_id": "238991_0012",
    "adset_id": "6001_7721",
    "campaign_id": "120330_7721",
    "form_id": "771200_55",
    "is_organic": false,
    "field_data": [
      {"name": "full_name", "values": ["Customer Name"]},
      {"name": "phone_number", "values": ["+201000000000"]},
      {"name": "email", "values": ["name@example.com"]},
      {"name": "preferred_unit_type", "values": ["Townhouse"]}
    ]
  }
  ```

  - **`adset_id` is the routing key.** Meta's default response doesn't
    include it, so ask for it with `fields=`. Without it every lead waits in
    staging.
  - `field_data` names the parser recognises: `full_name`/`name`,
    `first_name` + `last_name`, `phone_number`/`phone`/`mobile`/
    `mobile_number`, `email`/`email_address`. Every other question is kept
    in `Lead.answers` (at most 50, each cut to 500 characters).
- **On failure:** raise `campaigns.integrations.base.IntegrationError` with
  a message staff can act on, for example "Meta refused the token
  (error 190): renew META_ACCESS_TOKEN". Never let `requests` exceptions
  escape: catch them and raise `IntegrationError`.

### What happens when it fails

`leads.services.process` marks the `InboundLead` `failed`, stores your
message in `error`, adds one to `attempts` and raises again. django-q2
then retries the task (`Q_CLUSTER`: `max_attempts` 3, `retry` 300 seconds,
`timeout` 120 seconds). After the last attempt the task stays under
"Failed tasks" in the admin, and staff can select the leads under "Leads
waiting" and use **Route the selected leads again**. The lead is never lost, and running
`process` twice never creates two leads.

Keep each call well under the 120-second task timeout: use a request
timeout of about 10 seconds.

### Skeleton

Create `campaigns/integrations/meta.py`:

```python
"""The Meta Graph API client (docs/INTEGRATION_GUIDE.md)."""

import logging

import requests
from django.conf import settings

from .base import AdPlatformClient, IntegrationError

logger = logging.getLogger(__name__)

LEAD_FIELDS = "id,created_time,ad_id,adset_id,campaign_id,form_id,is_organic,field_data"
TIMEOUT_SECONDS = 10


class MetaClient(AdPlatformClient):
    def _graph_url(self, path):
        return f"https://graph.facebook.com/{settings.META_GRAPH_VERSION}/{path}"

    def fetch_lead(self, lead_id):
        try:
            response = requests.get(
                self._graph_url(lead_id),
                params={"fields": LEAD_FIELDS, "access_token": settings.META_ACCESS_TOKEN},
                timeout=TIMEOUT_SECONDS,
            )
        except requests.RequestException as error:
            raise IntegrationError(f"Meta could not be reached: {error.__class__.__name__}") from error
        data = response.json() if response.content else {}
        if response.status_code != 200 or "error" in data:
            error = data.get("error", {})
            # Never put the token in the message: it is shown to staff.
            raise IntegrationError(
                f"Meta refused lead {lead_id}: {error.get('message', response.status_code)} "
                f"(code {error.get('code', '?')})"
            )
        return data
```

Then:

1. **Settings** (`leadshub/settings.py`, next to `META_APP_SECRET`):

   ```python
   META_ACCESS_TOKEN = os.environ.get("META_ACCESS_TOKEN", "")
   META_GRAPH_VERSION = os.environ.get("META_GRAPH_VERSION", "v23.0")  # check Meta's current version
   ```

   Add both to `.env.example` with an empty value and a comment.

2. **Turn the client on.** Make `AD_PLATFORM_CLIENTS` come from the
   environment, so development can keep the fake client:

   ```python
   AD_PLATFORM_CLIENTS = {"meta": "campaigns.integrations.meta.MetaClient"} if META_ACCESS_TOKEN else {}
   ```

3. **`requests`** is not installed yet: add it to `requirements.txt`. Docker
   rebuilds the image by itself when that file changes.

4. **Tests** in `campaigns/tests.py` (or `campaigns/tests/test_meta.py`):
   mock HTTP with `unittest.mock.patch("requests.get")`, never call Meta.
   Cover at least:
   - it asks for `adset_id` in `fields` and returns the JSON as it is;
   - a Graph error (HTTP 400 with `{"error": {...}}`) raises
     `IntegrationError`, and the message doesn't contain the token;
   - a timeout or connection error raises `IntegrationError`;
   - end to end with `override_settings(AD_PLATFORM_CLIENTS={"meta":
     "campaigns.integrations.meta.MetaClient"})`: a signed webhook with a
     mocked Graph response creates a `Lead` in the right office (copy the
     setup of `WebhookTests` in `leads/tests.py`).

### The access token

There is no token in the settings. Each Business Manager is connected in
the admin (Ad accounts → Business Managers → "Connect with Facebook"), which
stores its system-user token encrypted on `adops.BusinessManager`
(US-META-01, `META_TOKEN_KEYS`). `fetch_lead` gets only the lead id, so it
tries each connected Business Manager, oldest first, until one can read the
lead. A token Meta reports expired or revoked (error 190 or 102) is marked
invalid and skipped until it is reconnected; a permission error on one Page
(10 or 200) is not.

Connecting (or reconnecting) also loads the business's ad accounts into
`adops.AdAccount`: owned ones first, then ones shared with it. A new account
is healthy if Meta says it is active, otherwise disabled. An account already
known keeps its health and gets Meta's name and currency; one kept under
another Business Manager moves only if this business owns it. Nothing is
deleted. If Meta fails while loading, the token is kept and the admin shows
a warning; reconnect to try again.

Connecting (or reconnecting) also subscribes every Page the business can use
(owned and shared) to the app's `leadgen` webhook. A Page Meta refuses is
named in the admin with Meta's full error; the connection is kept. Nothing
about Pages is stored: "Build on Meta" asks Meta whether the chosen Page is
subscribed and refuses it otherwise, with "Reconnect <Business Manager> with
Facebook first".

Each Business Manager's token needs `leads_retrieval` and
`pages_manage_metadata` (set in the Facebook Login configuration,
`.env.example`), the Pages as assets, and the app
allowed under each Page's *Settings → Leads access* (Lead Access Manager),
or Meta answers "permission error" even with a valid token.

## 3. Set the webhook secrets

Both webhooks **refuse every request while their secret is empty**
(HTTP 403), so nothing reaches the CRM unsigned.

| Variable | Value | Used for |
|---|---|---|
| `META_APP_SECRET` | The Meta app's *App secret* (App settings → Basic) | Checking `X-Hub-Signature-256` on every POST |
| `META_WEBHOOK_VERIFY_TOKEN` | Any long random string you choose | Answering Meta's subscription check (GET) |
| `GOOGLE_LEAD_FORM_KEY` | Any long random string you choose | Must equal the *Key* typed in each Google lead form's webhook |

Locally they go in `.env`, then restart the server. In production:

```
fly secrets set META_APP_SECRET=... META_WEBHOOK_VERIFY_TOKEN=... GOOGLE_LEAD_FORM_KEY=...
```

## 4. Subscribe the webhooks

The URLs have no language prefix and need no sign-in:

- Meta: `https://<host>/api/v1/webhooks/meta/leadgen`
- Google: `https://<host>/api/v1/webhooks/google/leadform`

Both must be public HTTPS. For local work, expose port 8000 with a tunnel
(for example `cloudflared tunnel --url http://localhost:8000` or `ngrok http
8000`) and add the tunnel's host to `ALLOWED_HOSTS` and
`CSRF_TRUSTED_ORIGINS` in `.env`.

### Meta

1. In the Meta app (developers.facebook.com → your app → *Webhooks*), choose
   the **Page** object, enter the callback URL and the same value as
   `META_WEBHOOK_VERIFY_TOKEN`, then *Verify and save*. Meta sends:

   ```
   GET /api/v1/webhooks/meta/leadgen?hub.mode=subscribe&hub.verify_token=<token>&hub.challenge=<n>
   ```

   LeadsHub answers `<n>` with HTTP 200 when the token matches, and 403
   otherwise.
2. Subscribe to the **`leadgen`** field of the Page object.
3. Each Page the ads run from must be subscribed to the app. Connect or
   Reconnect with Facebook does it for every Page of the Business Manager
   (section 2); it calls, with each Page's token:

   ```
   POST https://graph.facebook.com/<version>/<page_id>/subscribed_apps?subscribed_fields=leadgen
   ```

   A Page shared with the Business Manager later needs a Reconnect: until
   then "Build on Meta" refuses it.
4. The app must be **Live** (not in development mode) to receive real leads
   from Pages it doesn't own.

What Meta then posts for each lead (SRS §6.1):

```json
{
  "object": "page",
  "entry": [{
    "id": "109823471029",
    "time": 1762595520,
    "changes": [{
      "field": "leadgen",
      "value": {"ad_id": "238991_0012", "form_id": "771200_55",
                "leadgen_id": "900183_441", "created_time": 1762595518}
    }]
  }]
}
```

with the header `X-Hub-Signature-256: sha256=<HMAC-SHA256 of the raw body,
keyed by the app secret>`. One body may hold several leads; each is stored
on its own. Changes whose `field` isn't `leadgen` are ignored.

### Google Ads

1. In Google Ads, open the **lead form asset** → *Lead delivery option* →
   *Webhook integration*.
2. **Webhook URL:** the Google URL above. **Key:** the value of
   `GOOGLE_LEAD_FORM_KEY`.
3. Repeat for every lead form. The routing ID is the Google Ads
   **`campaign_id`**, so the media buyer records that ID on "Create
   campaign".

Google posts the whole lead, so nothing is fetched. `parsers.google_details`
reads:

```json
{
  "lead_id": "TeSter-123",
  "campaign_id": 21000000001,
  "form_id": 4000000001,
  "google_key": "<GOOGLE_LEAD_FORM_KEY>",
  "is_test": false,
  "lead_submit_time": "2026-11-03 10:42:00+0000",
  "user_column_data": [
    {"column_id": "FULL_NAME", "string_value": "Customer Name"},
    {"column_id": "PHONE_NUMBER", "string_value": "+201000000000"},
    {"column_id": "EMAIL", "string_value": "name@example.com"},
    {"column_name": "Preferred unit type", "string_value": "Townhouse"}
  ]
}
```

`google_key` is checked, then dropped before the lead is stored.

## 5. Answers the webhooks give

| Response | Meaning |
|---|---|
| `200 {"received": N}` | Stored. `N` is how many new leads; `0` means repeats of leads already stored (networks retry, and that is safe) |
| `400` | The body isn't a JSON object, or is larger than 1 MB |
| `403` | Wrong or missing signature (Meta), wrong key (Google), or the secret isn't set. Logged as a warning by `leads.webhooks` |
| `405` | Wrong method (Google accepts only POST) |

The webhook answers straight away; routing happens in the background
(`make jobs` / the `jobs` process on Fly). With `DEBUG` on, tasks run inside
the request (`Q_SYNC`), so you see the result without the job runner.

## 6. Check it works

### Without Meta (any time)

```
.venv/bin/python manage.py replay_sample_leads --adset <ad set ID> --count 5
```

It sends sample §6.1 webhooks through the whole chain, with the fake Graph
API in `campaigns/integrations/fake.py`. Use the ad set ID a media buyer
recorded on "Create campaign" (or a pool's ad set) to see leads delivered,
or any other ID to see them wait. It refuses to run with `DEBUG` off.

A signed request by hand, against your local server:

```bash
SECRET='<META_APP_SECRET>'
BODY='{"object":"page","entry":[{"id":"1","time":1,"changes":[{"field":"leadgen","value":{"leadgen_id":"manual-1","ad_id":"1","form_id":"1","created_time":1}}]}]}'
SIG=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" | sed 's/^.* //')
curl -i -X POST http://localhost:8000/api/v1/webhooks/meta/leadgen \
  -H 'Content-Type: application/json' \
  -H "X-Hub-Signature-256: sha256=$SIG" \
  --data "$BODY"
```

Expect `200 {"received": 1}`. With the manual client, the lead then fails
with "Fetching leads from meta is not connected yet". That shows the
webhook works and `fetch_lead` is the next step.

### With Meta

1. Record a campaign first: as a media buyer, approve a request in the
   review queue and use **Create campaign** with the real ad set ID (or open
   a pool for it).
2. Open Meta's **Lead Ads Testing Tool**
   (developers.facebook.com/tools/lead-ads-testing), choose the Page and
   form, and create a test lead. Delete the previous test lead first: Meta
   allows one per form and user.
3. Watch it arrive:
   - The broker's `/portal/leads/` shows it without a reload.
   - Admin → Lead routing → *Leads waiting* shows anything that didn't
     route, with `status`, `error` and `attempts`.
   - Admin → *Routing draws* shows the draw: seed, weights and the office
     drawn.
   - Each lead's detail page shows its delivery time. The target is 60
     seconds (FR-7.12); slower ones are logged as warnings by
     `leads.services`.

### With Google

On the lead form's webhook settings, use **Send test data**. It arrives with
`is_test: true` and **never reaches a broker** (decided 2026-12-13, ROADMAP
M7). `leads.services` stores it, reads its routing ID and stops: it is
listed under *Leads waiting* with the status *Test lead, not routed* (filter
by status or *test lead*). It doesn't count in the sidebar's waiting badge,
and *Route the selected leads again* skips it. So it is safe to send test
data to production; to check the routing ID, compare the test lead's
*routing ID* with the `campaign_id` recorded on "Create campaign".

To see a Google lead go all the way to a broker, use a real submission of
the live form (Google's form preview), not "Send test data".

Meta's Lead Ads Testing Tool sends no test flag, so its leads are routed
like real ones: send them only to a campaign recorded for testing.

## 7. Troubleshooting

With Claude Code, the `meta-devtools` MCP checks the live Meta app for you
(CLAUDE.md, "Meta devtools MCP"): `devtools:debug-webhooks` for leads that
don't arrive, `devtools:debug-errors` for a Meta error code.

| What you see | Likely cause |
|---|---|
| Meta's *Verify and save* fails | `META_WEBHOOK_VERIFY_TOKEN` differs from what you typed, isn't set, or the server wasn't restarted after `.env` changed. The URL must be HTTPS and public |
| Every POST gets 403 | `META_APP_SECRET` is wrong or empty. The signature covers the raw body: a proxy that changes the body breaks it |
| Leads are `failed` with "not connected yet" | `META_APP_ID` is empty, so `AD_PLATFORM_CLIENTS` keeps the manual client |
| Leads are `failed` with "No Business Manager is connected" | Connect one in the admin (Ad accounts → Business Managers) |
| Leads are `failed` with a Meta permission error | No connected Business Manager can read that Page's leads: its token lacks `leads_retrieval`, the Page isn't an asset of the System User, or the app isn't allowed in the Page's Leads access |
| The Lead Ads Testing Tool's *Track status* says "CRM access has been revoked from Lead Access Manager", and no POST arrives | The Page restricts Leads access and the app isn't allowed. Meta has no API for this: a business admin opens Business settings → Integrations → Leads access → the Page → CRMs and assigns the app (and lists the system user under People). Connect reminds staff of it |
| A lead is `failed` and its error ends with "Leads access" | Meta refused `GET /{leadgen_id}` (100/33, 10 or 200): the app or the system user isn't allowed under the Page's Leads access, or the token lacks `leads_retrieval` |
| "Build on Meta" says the Page doesn't send its leads | The Page isn't subscribed to the app's `leadgen` webhook: it was shared after the last Connect, someone removed the app in the Page's settings, or the token lacks `pages_manage_metadata`. Reconnect the Business Manager and read the Page's message |
| Leads are `unmapped` with an empty routing ID | `fetch_lead` didn't ask for `adset_id` in `fields` |
| Leads are `unmapped` with a routing ID | No campaign or pool was recorded with that ID yet. They are delivered when it is (`route_waiting`); check the ID typed on "Create campaign" |
| A Google lead is `test` and no broker got it | It was sent with "Send test data" (`is_test: true`). Test leads are never routed; that is intended |
| Nothing happens after the 200 | The job runner isn't running (`make jobs` locally, the `jobs` process on Fly) and `DEBUG` is off |

## 8. Optional: ad account health (ROADMAP M9)

Campaigns run on the platform's own ad accounts (admin → Ad accounts). When
Meta disables one, staff mark it disabled there; its campaigns halt, their
leads wait in staging, and relaunch tasks open in the review queue.

This is automatic for Meta accounts whose Business Manager is connected
(`MetaClient.account_health(account)`, done). Return `"disabled"` when Meta reports
the account can't run ads (`GET /{account.external_id}?fields=account_status`;
1 is active, anything else is not), `"healthy"` when it can, and raise
`IntegrationError` on a failed call. A schedule (`adops.services.check_health`)
already asks every 15 minutes; with the manual client it changes nothing.
Test it with `FakeClient.health` (`adops/tests.py`,
`test_the_network_check_disables_what_it_reports`).

`launch()` builds the campaign on Meta for "Build on Meta" on the review
task page (`reviews.services.build_on_network`, `ad_channels/build.py`);
"Create campaign" by hand still works for every network.

## 9. Rules to keep

- Never send age or gender targeting (FR-5.14).
- Don't change `Campaign.status` or create `Lead` rows in a client. The
  client fetches; `leads.services` decides.
- Don't touch `Lead.charged_amount_usd` or the wallet. Deducting a fee on
  delivery waits for ROADMAP Q4.
- `LeadEvent` and `RoutingDrawLog` can't be changed after they are written
  (the models raise `Immutable`).
- Every task ships with tests, and tests never call Meta or Google.
  Run `make test` and `make check` before opening the pull request.
- Cite the SRS IDs (`FR-7.x`, §6.1) in code, tests and commits.

## Where to look

| File | What it holds |
|---|---|
| `campaigns/integrations/base.py` | The client contract (`AdPlatformClient`, `IntegrationError`) |
| `campaigns/integrations/fake.py` | The fake Graph API and §6.1 samples used by tests and `replay_sample_leads` |
| `leads/webhooks.py` | The two webhook views and the signature check |
| `leads/parsers.py` | How Meta's and Google's formats become `LeadDetails` |
| `leads/services.py` | Intake, `process`, routing, `route_waiting`, `route_again` |
| `leads/routing.py` | The weighted draw and its replay |
| `campaigns/selectors.py` | `routing_candidates`: routing ID → campaigns and pool |
| `leads/tests.py` | End-to-end examples (`WebhookTests`, `RoutingTests`) |
| `adops/services.py` | Disabling an account, relaunch tasks, the scheduled health check |
| `docs/INTEGRATIONS.md` | The full contract, OAuth and launching campaigns |
