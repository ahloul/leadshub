# Meta refuses to give LeadsHub the leads (error 3): `leads_retrieval` has Standard Access only

- **Date found:** 2026-12-18
- **Status:** open. Blocks real leads in production
- **Area:** Meta lead intake (SRS §4.3, §6.1; FR-7.6, FR-7.12)
- **Meta app:** `leadshub-dev-app` (ID `4555859614627758`), business portfolio `1779182490077739`
- **Tracked as:** gap G17 in `docs/META_INTEGRATION_MAP.md`

## Summary

Meta delivers the lead webhook to LeadsHub, but then refuses to give us the
lead's answers. The refusal happens because our app only has **Standard
Access** to the `leads_retrieval` permission. With Standard Access, Meta lets
an app read only the leads submitted by people who hold a role on the app
(admins, developers, testers). Any lead from a real customer is refused, so
it never reaches a broker.

To get **Advanced Access**, the business portfolio that owns the app must
pass **Meta business verification**. It hasn't yet.

## What happens

1. Someone submits the lead form (here: a test lead from Meta's Lead Ads
   Testing Tool).
2. Meta sends the `leadgen` webhook to `POST /api/v1/webhooks/meta/leadgen`.
   LeadsHub checks the signature and stores an `InboundLead`. ✅
3. LeadsHub asks Meta for the lead: `GET /v27.0/{leadgen_id}`
   (`campaigns/integrations/meta.py` → `MetaClient.fetch_lead`). ❌ Meta answers:

   ```
   (#3) Apps in dev mode should only access leads submitted from App special roles
   (testers, developers, admin) (OAuthException, Meta error 3, trace AxW5trxM1VLs94Y2N3k5zxz)
   ```

4. The `InboundLead` is marked `failed` and retried 3 times, 5 minutes
   apart. Every retry fails the same way. The lead never reaches a broker's
   pipeline.

Meta's message says "dev mode" although the app is in Live mode. For this
call, Standard Access behaves like development mode.

## Evidence

**Server log** (lead `2081761955861675`):

```
campaigns.integrations.base.IntegrationError: No connected Business Manager could read lead
2081761955861675 (1 tried): (#3) Apps in dev mode should only access leads submitted from App
special roles (testers, developers, admin) (OAuthException, Meta error 3, trace AxW5trxM1VLs94Y2N3k5zxz)
```

**App state, read with the Meta devtools MCP:**

| Check | Value |
|---|---|
| App mode | Live (`is_live: true`) |
| `leads_retrieval` | `standard_access: true`, `advanced_access: false`, requirement `ONLY_BV` |
| Business verification | `business_verification_passes: false` |
| App Review submissions | none (`NO_SUBMISSION`) |
| Can submit | `can_submit: true`, privacy policy set |
| Compliance | `compliant`, no required actions or violations |

Five more permissions the lead and campaign flow uses are in the same state
(Standard only, requirement `ONLY_BV`): `ads_management`,
`pages_read_engagement`, `pages_manage_ads`, `pages_show_list`,
`business_management`. So is `pages_manage_metadata`, which subscribes
Pages to the webhook.

## Root cause

Meta's access levels ([Access Levels](https://developers.facebook.com/documentation/development/graph-api/overview/access-levels)):

- **Standard Access:** the permission works only for data of people with a role on the app.
- **Advanced Access:** the permission works for everyone.

The person who submits a lead counts as the lead's owner. A real customer
has no role on our app, so with Standard Access Meta refuses to show us
their lead.

## Impact

- **Production:** no lead from a real customer can be read. Every one ends
  `failed` under Admin → **Leads waiting**, and no broker receives it. This
  breaks the core promise of the product (SRS §4.3) and FR-7.12 (under 60
  seconds from webhook to the broker's CRM).
- **Development:** test leads work only when they are created by a Facebook
  account with a role on `leadshub-dev-app`.
- **Not affected:** receiving the webhook, signature checks, storage, the
  Page subscription, and Leads access (Lead Access Manager). These all work.

## Fix

1. **Verify the business portfolio** `1779182490077739`: Business settings
   → **Security center** → **Start verification**
   (https://business.facebook.com/settings/security?business_id=1779182490077739).
   Needs the legal name and address as on official documents, a commercial
   registration or tax card, and a business phone, email or domain. Meta
   reviews it in a few days.
2. **Make at least one API call per permission** (Meta requires 1 call for
   each). A Reconnect with Facebook and one "Build on Meta" make them.
3. **Request Advanced Access** in the App Dashboard → App Review →
   **Permissions and features**
   (https://developers.facebook.com/apps/4555859614627758/app-review/permissions/)
   for:
   - `leads_retrieval`;
   - `ads_management`;
   - `pages_read_engagement`;
   - `pages_manage_ads`;
   - `pages_show_list`;
   - `business_management`;
   - `pages_manage_metadata`.

   The app is set up for its own business, so this step is done in the
   dashboard, not through an API. Because the requirement is `ONLY_BV`, no
   full App Review submission (screencast, written use case) is expected;
   the dashboard confirms it.

## Workaround until fixed

Create test leads while signed in to Facebook as an account with a role on
`leadshub-dev-app` (App Dashboard → **App roles** → **Testers**). Those
leads are read normally.

## How to confirm it is fixed

1. The Meta devtools MCP reports `leads_retrieval` with
   `advanced_access: true`.
2. A test lead created by an account **without** a role on the app reaches
   Admin → **Leads waiting** as `unmapped` (or `delivered` when it comes
   from a known ad set), not `failed` with Meta error 3.
3. The Business Manager's **Next steps** panel shows ✅ "Leads arrive" for
   the Page.

## Related fix made while investigating

With `DEBUG` on, the lead is read inside the webhook's own request. Before
commit `817f8c8`, this error also made the webhook answer Meta with HTTP 500,
so Meta kept resending it. The webhook now always answers 200 once the lead
is stored. The failure stays on the `InboundLead` and is retried
(`leads/services.py` → `queue_processing`, `robust=True`;
test `test_meta_gets_200_even_when_reading_the_lead_fails`).

## References

- Meta: [Access Levels](https://developers.facebook.com/documentation/development/graph-api/overview/access-levels)
- Meta: [Retrieving Leads](https://developers.facebook.com/documentation/ads-commerce/marketing-api/guides/lead-ads/retrieving)
- Meta: [Testing and Troubleshooting lead ads](https://developers.facebook.com/documentation/ads-commerce/marketing-api/guides/lead-ads/testing-troubleshooting)
- Repo: `docs/META_INTEGRATION_MAP.md` (G17, permissions table), `docs/INTEGRATION_GUIDE.md` §7
