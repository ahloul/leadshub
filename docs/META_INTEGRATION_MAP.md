# LeadsHub ↔ Meta integration map

**The single source of truth for how LeadsHub talks to Meta.** Any change
that touches Meta updates this file in the same change (CLAUDE.md, "Meta
integration map").

- **Written:** 2026-12-18, from commit `7012cf4` (branch `feat/meta-leads-init`).
- **Meta facts checked** through the Meta devtools MCP on 2026-12-18: docs
  search, and the live state of the dev app `leadshub-dev-app`
  (ID `4555859614627758`, owned by business `1779182490077739`).
- **Graph API version:** `v27.0` (`META_API_VERSION`, `leadshub/settings.py:307`).

How to read the tags:

| Tag | Means |
|---|---|
| **[code]** | What the code does today (file:line) |
| **[repo doc]** | What SRS, ROADMAP or the guides say should happen |
| **[Meta doc]** | What Meta's developer docs say, with the page |
| **[Meta live]** | What the MCP read from the dev app on 2026-12-18 |
| **[unverified]** | From general knowledge; not confirmed in Meta's docs or our code |

Meta doc pages cited below (short names used in the tables):

| Short name | Page |
|---|---|
| FLfB | [Facebook Login for Business](https://developers.facebook.com/documentation/facebook-login/facebook-login-for-business) |
| Lead webhooks | [Meta Webhooks for Lead Ads](https://developers.facebook.com/documentation/ads-commerce/marketing-api/guides/lead-ads/quickstart/webhooks-integration) |
| Retrieving | [Retrieving Leads](https://developers.facebook.com/documentation/ads-commerce/marketing-api/guides/lead-ads/retrieving) |
| Testing | [Lead Ads Testing and Troubleshooting](https://developers.facebook.com/documentation/ads-commerce/marketing-api/guides/lead-ads/testing-troubleshooting) |
| SAC | [Special Ad Categories](https://developers.facebook.com/documentation/ads-commerce/marketing-api/audiences/special-ad-category) |
| Lead forms | [Lead Forms for Ads](https://developers.facebook.com/documentation/ads-commerce/marketing-api/guides/lead-ads/create) |
| Client pages | [Business Client Pages](https://developers.facebook.com/documentation/ads-commerce/marketing-api/reference/business/client_pages) |
| App subscriptions | [App Subscriptions edge](https://developers.facebook.com/docs/graph-api/reference/app/subscriptions/) (not agent-readable; seen in search excerpts only) |
| BV | [Business Verification](https://developers.facebook.com/documentation/development/release/business-verification) |
| Permissions | [Permissions Reference](https://developers.facebook.com/documentation/development/permissions) |
| System users | [System Users overview](https://developers.facebook.com/docs/business-management-apis/system-users/overview/) |

---

## 1. Component map

Solid arrows are done by our code. Dotted arrows are set up by hand in a
Meta UI (or in our admin).

```mermaid
flowchart LR
  subgraph META["Meta"]
    APP["Meta developer app<br/>(App ID, App secret)"]
    FLFB["Facebook Login for Business<br/>configuration (config_id)"]
    WH["App webhook subscription<br/>Page object · leadgen field"]
    subgraph BM["Business portfolio (Business Manager) ×3+"]
      SU["Business integration<br/>system user + token"]
      ADACC["Ad accounts ×14+"]
      PAGE["Platform Pages<br/>(dark pages)"]
      IG["Instagram accounts<br/>linked to Pages"]
      LAM["Leads access<br/>(Lead Access Manager)"]
      CERT["Housing non-discrimination<br/>certification"]
    end
    BPAGE["Broker's own Page / IG<br/>(broker's business)"]
    FORM["Instant forms (lead forms)"]
    SUBAPP["Page subscribed_apps<br/>(our app + leadgen)"]
    CAMP["Campaign → ad set → ads<br/>(HOUSING, EG)"]
    LEAD["Lead (leadgen_id)"]
    DS["Datasets / Pixel /<br/>Conversions API<br/>(not used)"]
  end

  subgraph LH["LeadsHub"]
    LBM["adops.BusinessManager<br/>(token encrypted)"]
    LACC["adops.AdAccount"]
    ML["ad_channels.MetaLaunch"]
    PC["PlatformCampaign / CampaignPool"]
    CA["campaigns.ConnectedAccount"]
    WHV["/api/v1/webhooks/meta/leadgen"]
    IL["leads.InboundLead"]
    LD["leads.Lead"]
  end

  APP -.->|"create, settings, use cases"| FLFB
  APP -.->|"set callback URL + verify token"| WH
  FLFB -->|"Connect: dialog + code exchange"| SU
  SU -->|"token stored"| LBM
  LBM -->|"load owned + client ad accounts"| LACC
  LBM -->|"list owned + client Pages"| PAGE
  LBM -->|"POST subscribed_apps (Page token)"| SUBAPP
  PAGE --- IG
  PAGE -.->|"created by hand"| FORM
  BPAGE -.->|"broker shares as partner"| BM
  CA -.->|"staff mark verified"| BPAGE
  LAM -.->|"admin assigns our app per Page"| PAGE
  CERT -.->|"admin accepts once"| ADACC
  ML -->|"Build on Meta"| CAMP
  CAMP --> FORM
  CAMP -->|"ad set ID = routing key"| PC
  FORM --> LEAD
  SUBAPP --> WH
  WH -->|"signed POST"| WHV
  WHV --> IL
  IL -->|"GET /{leadgen_id}"| LEAD
  IL -->|"route by adset_id"| LD
  LACC -->|"account_status every 15 min"| ADACC
```

| Component | What it is | Why LeadsHub needs it |
|---|---|---|
| Meta developer app | Our app on developers.facebook.com, with an App ID and App secret | Every API call and every webhook goes through it. The secret signs webhooks and `appsecret_proof` [code] `client.py:114`, `webhooks.py:394` |
| Facebook Login for Business configuration | A saved login setup: token type, assets, permissions. It has a configuration ID | "Connect with Facebook" opens it. It gives a system-user token without anyone copying a token [code] `adops/admin.py:317`, [Meta doc] FLfB |
| Business portfolio (Business Manager) | Meta's container for a business's ad accounts, Pages and people | Campaigns run only on platform-owned accounts spread across several BMs (FR-6.10, FR-6.11: ≥14 accounts, ≥3 BMs) [repo doc] SRS §4.2 |
| Business integration system user + token | A non-human user Meta creates in the BM when it installs our app through FLfB. Its token doesn't expire by default | Server-to-server calls with no person signed in: build, pause, read leads [Meta doc] FLfB "Comparison"; [code] `adops/models.py:89` |
| Ad accounts | Where campaigns are billed and run | LeadsHub picks the least-loaded healthy one per campaign [code] `adops/selectors.py`; health from `account_status` |
| Platform Pages (dark pages) | Facebook Pages the platform owns, used as the ad's identity | Dark-page and pooled campaigns run from them (FR-4.3, FR-7.1) [code] `build.py:243` |
| Instagram accounts | Instagram business accounts linked to a Page | Ads show on Instagram as that account (`instagram_user_id`) [code] `client.py:350` |
| Broker's own Page / Instagram | A Page in the broker's own business | "Own account" campaigns run under the broker's identity (FR-4.4, FR-7.2). The broker must share it with a platform BM first [code] `build.py:243-250` |
| Instant forms (lead forms) | The form a person fills in inside Facebook/Instagram | A lead ad needs one; the build picks an active form of the Page [code] `client.py:237` |
| Leads access (Lead Access Manager) | A per-Page setting in Business settings saying which CRMs and people may read leads | If the Page restricts it and our app isn't allowed, Meta sends no webhook and refuses `GET /{leadgen_id}` [code] `campaigns/integrations/meta.py:245`, [Meta doc] Retrieving "Note" |
| Page `subscribed_apps` | The Page "installing" our app for chosen webhook fields | Without `leadgen` on it, Meta sends no lead webhooks for that Page [Meta doc] Lead webhooks "Install Your App" |
| App webhook subscription | The app-level setting: Page object, callback URL, verify token, fields | Tells Meta where to POST [Meta live] dev app: `page` with `leadgen`, `leadgen_update`, enabled, callback on an ngrok host |
| Campaign → ad set → ads | What "Build on Meta" creates: `OUTCOME_LEADS`, `HOUSING` + `EG`, paused then active | The ad set ID is the routing key for leads (FR-7.6) [code] `client.py:287-365` |
| Housing non-discrimination certification | A policy a business admin accepts before housing ads run | Without it ads get issue `2859024` "Certification Required" [Meta doc] SAC "Troubleshooting" |
| Lead (`leadgen_id`) | One form submission | Webhook gives the ID; `GET /{leadgen_id}` gives `adset_id` and the answers [code] `client.py:185` |
| Datasets / Pixel / Conversions API | Meta's event sources for sending conversions back | **Not used.** No code or doc mentions them [code] `grep` found nothing. See section 6 |
| `adops.BusinessManager` / `AdAccount` | Our records of BMs (with the encrypted token) and their ad accounts | [code] `adops/models.py:71`, `:140` |
| `ad_channels.MetaLaunch` | One build on Meta, with each Meta ID saved as it returns | Resume or discard a failed build; pause/resume/end later [code] `ad_channels/models.py:27` |
| `leads.InboundLead` / `leads.Lead` | Raw webhook event first, then the routed lead | Never lose a lead; route in the background [code] `leads/services.py:81`, `:138` |

---

## 2. Manual steps (UI)

"Who": **Platform** = us, the LeadsHub developers/platform owner.
**Ops** = LeadsHub staff who are admins of the platform's Business Managers.
**Broker** = a broker office on its own Meta assets.

"Link": only a link from Meta's docs or one our code already uses. Click
paths in Meta's UIs move often; the ones marked [unverified] are from
general knowledge.

| # | Step | Where | Who | When | Repeat in prod? | Click path | Link | Automate? | Source |
|---|---|---|---|---|---|---|---|---|---|
| M1 | Create the Meta app (Business type, or with a use case that supports FLfB) | App Dashboard | Platform | Once per environment (a separate prod app is advised, see 6) | Yes | 1. developers.facebook.com → My Apps → Create app. 2. Pick the use cases "Capture & manage leads with Marketing API" and "Create & manage ads with Marketing API". 3. Link the business portfolio | no verified link | Partly: the devtools MCP can (`devtools_app_create`); our code doesn't | [Meta doc] FLfB "Create an app"; [Meta live] dev app has `MARKETING_API_LEADS_CAPTURE`, `MARKETING_API_ADS_MANAGEMENT` and 5 other use cases |
| M2 | Link the app to the platform's own business portfolio (the "tech provider" portfolio) | App Dashboard | Platform | Once per app | Yes | 1. App Dashboard → App settings → Basic. 2. Business portfolio → pick it [unverified path] | no verified link | MCP only (`devtools_app_business_manage`) | [Meta doc] FLfB "Requirements" (must be separate from the client's portfolio) |
| M3 | Fill app basics: privacy policy URL, terms URL, data deletion URL, icon, category, verified contact email, app domains | App Dashboard | Platform | Once per app | Yes | 1. App settings → Basic. 2. Fill each field. 3. Save | no verified link | No, UI only [unverified] | [Meta live] dev app: privacy and terms are `https://example.com/`, no data deletion URL, contact email not verified, domain is an ngrok host |
| M4 | Create the FLfB configuration: token type **System-user access token**, expiry **Never**, assets **ad accounts + Pages**, permissions (section 5). Copy the configuration ID to `META_LOGIN_CONFIG_ID` | App Dashboard | Platform | Once per app; again when permissions change | Yes | 1. Facebook Login for Business → Configurations. 2. + Create configuration. 3. Name it. 4. Token type System-user access token, expiration Never. 5. Assets: ad accounts, Pages. 6. Permissions. 7. Create, copy the ID | no verified link | No, UI only [unverified: no API found] | [Meta doc] FLfB "Create an app"; [code] `.env.example:92-102` |
| M5 | Add the callback to Valid OAuth Redirect URIs, exactly: `https://<host>/en/admin/adops/businessmanager/connect/callback/`. Set `META_LOGIN_REDIRECT_URI` to the same value behind a proxy | App Dashboard | Platform | Once per environment / host | Yes | 1. Facebook Login for Business → Settings. 2. Valid OAuth Redirect URIs → add. 3. Save [unverified path] | no verified link | No, UI only [unverified] | [code] `adops/admin.py:296-301`, `.env.example:98-105`; [Meta live] dev URI is on ngrok |
| M6 | Subscribe the app's webhook: object **Page**, callback `https://<host>/api/v1/webhooks/meta/leadgen`, verify token = `META_WEBHOOK_VERIFY_TOKEN`, field **leadgen** | App Dashboard | Platform | Once per environment / host | Yes | 1. App → Webhooks. 2. Choose Page. 3. Callback URL + verify token → Verify and save. 4. Subscribe to `leadgen` | no verified link | Yes: `POST /{app-id}/subscriptions` with the app token (`object=page`, `callback_url`, `verify_token`, `fields=leadgen`) [Meta doc] App subscriptions (excerpt only) | [repo doc] `INTEGRATION_GUIDE.md:252-264`; [Meta doc] Lead webhooks; [Meta live] subscribed with `leadgen`, `leadgen_update` |
| M7 | Set the secrets: `META_APP_ID`, `META_APP_SECRET`, `META_WEBHOOK_VERIFY_TOKEN`, `META_LOGIN_CONFIG_ID`, `META_LOGIN_REDIRECT_URI`, `META_TOKEN_KEYS`, `META_EGP_PER_USD`, `META_API_VERSION` | Fly secrets (`fly secrets set …`) | Platform | Once per environment; keys on rotation | Yes | 1. App secret from App settings → Basic. 2. Generate a Fernet key (`.env.example:107-108`). 3. `fly secrets set …` | n/a | n/a (our own config) | [code] `leadshub/settings.py:298-418`, `.env.example:74-109`; [repo doc] `INTEGRATION_GUIDE.md:234-238` |
| M8 | Verify the platform's business portfolio (Business Verification) | Business Settings (Security Center) | Platform / Ops | Once per portfolio | Yes (once, if prod uses the same portfolio) | 1. Business settings → Security Center → Start verification. 2. Upload documents [unverified path] | no verified link | No, UI only | [Meta doc] BV ("must be completed in the Facebook Business Manager"); [Meta live] `business_verification_passes: false`; every permission's requirement is `ONLY_BV` |
| M9 | Request Advanced Access / App Review for the permissions, and the Marketing API Access Tier, if needed (see 5 and open question Q1) | App Dashboard → App Review | Platform | Once per app; again for new permissions | Yes | 1. App Review → Permissions and features. 2. Request Advanced Access per permission. 3. Submit with screencast [unverified path] | no verified link | No (the MCP says it can't for this app's "own business" use model) | [Meta live] all permissions standard access only, advanced false; Access Tier needs 500 API calls; [Meta doc] FLfB "Requirements" |
| M10 | Switch the app to Live mode | App Dashboard | Platform | Once per app | Yes | 1. Top bar: App mode → Live [unverified path] | no verified link | No, UI only [unverified] | [repo doc] `INTEGRATION_GUIDE.md:275-276`; [Meta live] dev app already `live_mode` |
| M11 | Create the platform's Business Managers (≥3) and ad accounts (≥14). Add a payment method to each ad account | Business Settings / Ads Manager | Ops | Per BM / per ad account | Yes (prod uses real ones) | 1. business.facebook.com → create business. 2. Business settings → Accounts → Ad accounts → Add → Create. 3. Billing → add payment method [unverified path] | https://business.facebook.com/settings (used by our code) | Partly: Meta has business and ad-account creation APIs for some partners [unverified]; we don't plan it | [repo doc] SRS §4.2 (FR-6.10, FR-6.11); [code] `adops/selectors.py` (`BUSINESS_SETTINGS_URL`) |
| M12 | Accept Meta's non-discrimination policy for housing ads (else issue `2859024`) | Business Settings | Ops (a business admin) | Per BM | Yes | Meta says "Business Settings, then System Users" | [Help Center](https://www.facebook.com/business/help/338925176776440) (from Meta doc) | No, UI only | [Meta doc] SAC "Troubleshooting" |
| M13 | Create the platform's dark Pages, owned by a platform BM, and link an Instagram business account to each | Facebook / Meta Business Suite / Business Settings | Ops | Per Page | Yes | 1. Create the Page. 2. Business settings → Accounts → Pages → Add → the Page. 3. Page settings → Linked accounts → Instagram [unverified path] | no verified link | No [unverified] | [code] `build.py:243-250` (dark page = `owned` Page), `client.py:215` |
| M14 | Create instant (lead) forms on each Page the ads run from | Ads Manager / Meta Business Suite → Instant forms | Ops (or the broker on its own Page) | Per Page; per new form | Yes | 1. Meta Business Suite → All tools → Instant forms → Create form [unverified path] | no verified link | Yes: `POST /{page-id}/leadgen_forms` with a Page token | [Meta doc] Lead forms; [code] `build.py:285-288` ("Create one in Meta") |
| M15 | Connect each platform BM to LeadsHub: Admin → Ad accounts → Business Managers → **Connect with Facebook**, pick the business, the Pages and ad accounts, approve | LeadsHub admin + Meta's FLfB dialog | Ops (must have full control of the BM) | Per BM | Yes | 1. LeadsHub admin → Business Managers → Connect with Facebook. 2. In Meta's dialog: pick the business. 3. Select all ad accounts and Pages. 4. Approve | `https://www.facebook.com/v27.0/dialog/oauth?…&config_id=…` (built by our code) | The clicking in Meta's dialog can't be automated; everything after it is (A1–A6) | [code] `adops/admin.py:317-360`, `:381-422`; [Meta doc] FLfB ("tester must have a role on the app and full control of the client business") |
| M16 | Allow our app under **Leads access** for each Page (and the system user under People), when the Page restricts leads access | Business Settings | Ops (platform Pages); **Broker** (own Pages) | Per Page | Yes | Business settings → Integrations → Leads access → the Page → CRMs → assign the app (ID `META_APP_ID`) | https://business.facebook.com/settings (used by our code) | No: no API found in Meta's docs. Each Business Manager's admin page has a **Next steps** panel: every Page live from Meta (A10), the state of its latest lead, and one-click links to Business settings (`?business_id=`) and the Lead Ads Testing Tool | [code] `adops/admin.py:260-276`, `adops/selectors.py` (`meta_next_steps`), `leads/selectors.py` (`meta_page_leads`), `adops/templates/admin/adops/businessmanager/next_steps.html`, `campaigns/integrations/meta.py:243-248`; [Meta doc] Retrieving "Note"; [repo doc] `INTEGRATION_GUIDE.md:422` |
| M17 | Broker shares its own Page (and Instagram) with a platform BM as a partner | Broker's Business Settings | **Broker** | Per broker Page | Yes | 1. Business settings → Accounts → Pages → the Page → Assign partners. 2. Enter the platform BM's business ID. 3. Give the ad-related tasks [unverified path] | no verified link | No: `client_pages` can only be read by API | [Meta doc] Client pages ("Creating: You can't perform this operation"); [code] `client.py:214` (`client_pages`), `build.py:247-250` |
| M18 | Staff verify the broker's typed handle and set its Meta ID (`external_id`) | LeadsHub admin → Connected accounts → mark verified | Ops | Per broker account | Yes | 1. Admin → Connected accounts → the row. 2. Fill `external_id` (Page ID or Instagram user ID). 3. Action "Mark verified" | n/a | Planned: OAuth `connect_url` / `verify_account` (ROADMAP Q11) | [code] `campaigns/admin.py:48-50`, `build.py:232-241`; [repo doc] `INTEGRATIONS.md:50-51`, ROADMAP Q11 |
| M19 | Reconnect the BM after a Page or ad account is added or shared, so it joins the system user's assets and gets subscribed | LeadsHub admin → the BM → **Reconnect with Facebook** | Ops | Per change | Yes | 1. Admin → the Business Manager → Reconnect with Facebook. 2. In Meta's dialog, select the new assets | (as M15) | Partly: the API sides run by themselves; Meta's dialog needs a person | [code] `build.py:253-257`; [Meta doc] FLfB ("can only access the assets designated … when they completed the flow") |
| M20 | Keep the Page's "App" platform enabled, so webhooks are sent | Page / Facebook settings | Ops / Broker | Per Page (rare) | Yes | Facebook → Settings → Apps and websites | https://www.facebook.com/settings?tab=applications (from Meta doc) | No | [Meta doc] Lead webhooks "Install Your App" |
| M21 | Test end to end with the Lead Ads Testing Tool | Meta developer tools | Platform / Ops | Per environment | Yes | 1. Open the tool. 2. Pick Page and form. 3. Create lead (delete the previous one first). 4. Track status | https://developers.facebook.com/tools/lead-ads-testing (from Meta doc) | No | [Meta doc] Testing (test leads are **organic**, see 6); [repo doc] `INTEGRATION_GUIDE.md:378-381` |
| M22 | Recheck tokens, and Reconnect a BM whose token was revoked | LeadsHub admin → Business Managers → action "Recheck tokens" / Reconnect | Ops | When a token breaks | Yes | 1. Select BMs → Recheck tokens. 2. Invalid ones → Reconnect with Facebook | n/a | Partly: errors 190/102 mark the token invalid by themselves; no scheduled recheck (decided) | [code] `adops/admin.py:470-472`, `sync.py:143-157` |
| M23 | Offboard a BM: remove our app from the BM's Connected apps (this kills its system-user token), then delete the BM in LeadsHub | Business Settings + LeadsHub admin | Ops | Per BM | When needed | Business settings → Integrations → Connected apps → our app → Remove | https://business.facebook.com/settings (used by our code) | No | [Meta doc] FLfB "Comparison: Token Invalidation"; [code] `adops/services.py:181` |
| M24 | Set the USD→EGP rate for EGP ad accounts | Fly secret `META_EGP_PER_USD` | Platform / Finance | Whenever the rate moves | Yes | `fly secrets set META_EGP_PER_USD=…` | n/a | Planned: M6's Finance-kept daily rate | [code] `build.py:175-190`, `.env.example:87-91` |

**Totals:** 24 manual steps. 15 are UI only in Meta (or no API found). 5
could be automated through Meta's API (M6, M14, and parts of M1, M2, M11).
4 are LeadsHub-side admin or config steps (M7, M18, M22, M24).

### Production setup checklist

In the order someone would do it, from a fresh Meta app to the first lead.

1. **Business portfolio** for the platform (the app owner). Start **Business
   Verification** now; it takes time (M8).
2. **Create the prod Meta app** with the leads and ads use cases, linked to
   that portfolio (M1, M2).
3. **App basics**: real privacy policy, terms, data deletion URL, verified
   contact email, the prod domain (M3).
4. **FLfB configuration**: system-user token, never expires, ad accounts +
   Pages, the permissions in section 5 (including `pages_read_engagement`).
   Copy the configuration ID (M4).
5. **Redirect URI**: `https://<prod host>/en/admin/adops/businessmanager/connect/callback/` (M5).
6. **Secrets on Fly**: `META_APP_ID`, `META_APP_SECRET`,
   `META_WEBHOOK_VERIFY_TOKEN`, `META_LOGIN_CONFIG_ID`,
   `META_LOGIN_REDIRECT_URI`, `META_TOKEN_KEYS`, `META_EGP_PER_USD` (M7).
   Deploy.
7. **Webhook**: Page object, `https://<prod host>/api/v1/webhooks/meta/leadgen`,
   verify token, field `leadgen` (M6). Verify and save must pass.
8. **App Review / Advanced Access** if open question Q1 says it's needed,
   then **Live mode** (M9, M10).
9. **Business Managers and ad accounts** (≥3 and ≥14), with payment
   methods (M11). In each BM, **accept the housing non-discrimination
   policy** (M12).
10. **Dark Pages** with linked Instagram, and an **instant form** on each (M13, M14).
11. **Connect with Facebook** for each BM in the LeadsHub admin, selecting
    every Page and ad account (M15). Read the admin's messages: ad accounts
    loaded, Pages subscribed, any Page that failed.
12. **Leads access**: for each Page, allow our app under CRMs (M16).
13. **Brokers with their own Page**: they share the Page as a partner and
    allow our app in Leads access (M17, M16). Staff verify the connected
    account (M18), then Reconnect the BM (M19).
14. **Test**: Lead Ads Testing Tool on a Page and form (M21). Expect the lead
    in Admin → Leads waiting (test leads are organic, so they have no ad
    set). Then a real lead from a small live campaign built with "Build on
    Meta" should reach the broker's `/portal/leads/` within 60 s (FR-7.12).

---

## 3. API-driven steps (automated by LeadsHub)

All calls go through `ad_channels/meta_ads/client.py` (`MetaClient`, its
own `FacebookAdsApi` per token, `appsecret_proof` on). "BISU token" = the
business integration system-user token stored on `adops.BusinessManager`.

| # | Capability | Meta endpoint / SDK call | Token and permissions | Status | Where in our code | Notes and edge cases |
|---|---|---|---|---|---|---|
| A1 | Start Connect (FLfB dialog) | `GET https://www.facebook.com/{v}/dialog/oauth?client_id&redirect_uri&state&config_id&response_type=code&override_default_response_type=true` | none (browser) | Implemented | `adops/admin.py:317-360` | `state` in session, single use. Refuses when the callback host differs from the admin's host (`:330-346`) |
| A2 | Trade the code for the BISU token | `POST /{v}/oauth/access_token` (client_id, client_secret, redirect_uri, code) | App secret | Implemented | `client.py:492-521`, `sync.py:38-41` | POST so the secret isn't in a URL. Code, secret and token scrubbed from errors |
| A3 | Find the business of the token | `GET /me?fields=client_business_id`, then `GET /{business}?fields=name` | BISU; `business_management` | Implemented | `client.py:170-183` | Fails clearly if the configuration doesn't give a system-user token. [Meta doc] FLfB "Get a client business ID" |
| A4 | Check the token can run ads | `GET /me/permissions`; `GET /{business}`; `GET /{business}/owned_ad_accounts?limit=1` | BISU; requires `ads_management`, `business_management` | Implemented | `client.py:126-145`, `sync.py:44-80`, admin "Recheck tokens" `adops/admin.py:470` | Checks only those 2 permissions, not `leads_retrieval` or the Page ones (gap G4) |
| A5 | Store the token encrypted | none (Fernet, `META_TOKEN_KEYS`) | n/a | Implemented | `ad_channels/crypto.py`, `adops/services.py:268` | Key rotation: first key encrypts, all decrypt |
| A6 | Load ad accounts | `GET /{business}/owned_ad_accounts`, `GET /{business}/client_ad_accounts` (fields id, name, account_status, currency) | BISU; `ads_management`, `business_management` | Implemented | `client.py:147-168`, `sync.py:83-96`, `adops/services.py:319` | Only on Connect/Reconnect; no schedule, no Sync button (decided 2026-12-15) |
| A7 | Check a hand-added ad account | same as A6, then match the ID | BISU | Implemented | `sync.py:160-180`, `adops/admin.py:548` | Refused when the BM isn't connected |
| A8 | List Pages (with linked Instagram) | `GET /{business}/owned_pages`, `GET /{business}/client_pages` (`id,name,instagram_business_account`) | BISU; `pages_show_list`, `business_management` | Implemented | `client.py:211-221` | One page of 100 per edge; no pagination (gap G10) |
| A9 | Subscribe each Page to `leadgen` | `GET /{page}?fields=access_token`; `GET /{page}/subscribed_apps`; `POST /{page}/subscribed_apps?subscribed_fields=<ours + leadgen>` | Page token (from BISU) + its own `appsecret_proof`; `pages_manage_metadata`, `pages_show_list`, `pages_read_engagement`, `ads_management`, `leads_retrieval` per Meta | Implemented | `client.py:223-264`, `sync.py:107-130`, `adops/admin.py:424-454` | Keeps the app's other fields. Requires `success: true`. Per-Page failures shown with Meta's text; Connect is kept. [Meta doc] Lead webhooks |
| A10 | Is a Page subscribed now? | `GET /{page}/subscribed_apps` | Page token | Implemented | `client.py:266-268`, `build.py:282`, `:505`, `sync.py` (`page_statuses`) | Checked live at build time and each time a Business Manager's admin page opens (Next steps panel); nothing stored. Not re-checked by itself after the build (gap G2) |
| A11 | List active lead forms | `GET /{page}/leadgen_forms?fields=id,name,status` | Page token; `pages_manage_ads`, `leads_retrieval` [unverified which one Meta checks] | Implemented | `client.py:237-243` | `ACTIVE` only. One page of 100 |
| A12 | Build on Meta | `GET /{act}?fields=currency`; `GET /search?type=adinterest`; `GET /{act}/campaigns` and `/{campaign}/adsets` (find by name); `POST /{act}/campaigns`; `POST /{act}/adsets`; `POST /{act}/adimages`; `POST /{act}/advideos`; `GET /{video}?fields=status`, `picture`; `POST /{act}/adcreatives`; `POST /{act}/ads`; `POST /{id}` status ACTIVE | BISU; `ads_management`, `pages_manage_ads`, `pages_read_engagement` [Meta doc] Permissions | Implemented | `build.py:475-556`, `client.py:270-369`, entry `reviews/services.py:307` | `OUTCOME_LEADS`, `HOUSING` + `EG`, `advantage_audience: 0`, never age/gender/zips (`client.py:98`). Name `LH-C-… · title · key` so a lost reply isn't built twice. Each ID saved as it returns. Images and reels only; carousels/zips refused (`build.py:360-373`). Landing-page destination refused (`build.py:234`). Country Egypt only; preset geo radius and lookalike not sent (G7) |
| A13 | Discard a failed build | `DELETE /{campaign}` | BISU; `ads_management` | Implemented | `build.py:570-601` | Deleting the campaign removes its ad sets and ads |
| A14 | Pause / resume / end a campaign | `POST /{campaign}` `status=PAUSED/ACTIVE/ARCHIVED` | BISU; `ads_management` | Implemented | `build.py:664-680`, `campaigns/integrations/meta.py:287-308`, `campaigns/services.py:623`, `:681` | Meta first, then our state. Refused for campaigns LeadsHub didn't build, pool members, halted ones |
| A15 | Change budget / end date | `POST /{adset}` `daily_budget` or `lifetime_budget`, `end_time` | BISU | Implemented | `build.py:683-705`, `client.py:371-374` | EGP accounts use `META_EGP_PER_USD` |
| A16 | Refresh from Meta | `GET /{campaign}?fields=effective_status`, `GET /{adset}?fields=effective_status,daily_budget,lifetime_budget,end_time` | BISU | Implemented | `build.py:708-726`, `client.py:379-389` | Picks up changes made in Ads Manager. Doesn't read `issues_info` (e.g. `2859024`) (G8) |
| A17 | Answer Meta's webhook check | our `GET /api/v1/webhooks/meta/leadgen` (`hub.mode`, `hub.verify_token`, `hub.challenge`) | `META_WEBHOOK_VERIFY_TOKEN` | Implemented | `leads/webhooks.py:406-415` | 403 while the token is empty |
| A18 | Receive leads | our `POST /api/v1/webhooks/meta/leadgen`, checks `X-Hub-Signature-256` | `META_APP_SECRET` | Implemented | `leads/webhooks.py:394-427`, `leads/services.py:81`, `leads/parsers.py:96` | Stores first, answers at once, routes in the background. Repeats ignored. Only `field == "leadgen"`; `leadgen_update` (subscribed on dev) is dropped |
| A19 | Fetch a lead | `GET /{leadgen_id}?fields=id,created_time,ad_id,adset_id,campaign_id,form_id,is_organic,field_data` | BISU; `leads_retrieval`, `ads_management`, `pages_show_list`, `pages_read_engagement`, `pages_manage_ads` per Meta | Implemented | `client.py:185-190`, `campaigns/integrations/meta.py:328-350`, `leads/services.py:138-200` | Tries each connected BM, oldest first. 190/102 marks a token invalid; 100/33, 10, 200 add the Leads access hint. Retries: 3 attempts, 300 s apart; then "Route again" by hand. [Meta doc] Retrieving |
| A20 | Ad account health | `GET /{act}?fields=account_status` | BISU; `ads_management` | Implemented | `campaigns/integrations/meta.py:310-326`, `adops/services.py:208`, schedule `leadshub/jobs.py:37` (every 15 min) | Not 1 → disabled → campaigns halt, relaunch tasks open. A BM without a working token is skipped |
| A21 | Connect a broker's own Page by OAuth | FLfB or Facebook Login, then `ConnectedAccount` verified | broker's token | **Planned** | `campaigns/integrations/base.py:38-49`; ROADMAP Q11; SRS §8.3 | Today: typed handle + staff verify (M18) |
| A22 | Relaunch automatically on a healthy account | `launch()` from the relaunch task | BISU | **Planned** | `docs/INTEGRATIONS.md:123-129` | Today the buyer records the new ad set by hand |
| A23 | Join an existing pool from "Build on Meta" | add an ad to the pool's ad set | BISU | **Partly**: joining stays on "Create campaign" | `docs/INTEGRATIONS.md:95-96` | |
| A24 | Read spend (insights) for the daily charge (FR-8.7) | `GET /{act or adset}/insights` [unverified fields] | BISU; `ads_read` or `ads_management` | **Gap** (ROADMAP §7 puts it out of scope: "staff enter both at first") | ROADMAP §7, SRS §8.1 | Needed before charging on actual spend |
| A25 | Backfill missed leads | `GET /{form}/leads` or `/{ad}/leads` with `filtering` on `time_created` | BISU; `leads_retrieval` | **Gap** (not planned) | — | Webhooks can be missed (outage, Page unsubscribed). [Meta doc] Retrieving "Bulk Read" |
| A26 | Subscribe the app webhook by API | `POST /{app-id}/subscriptions` | app token | **Gap** (candidate) | — | See M6 |
| A27 | Create lead forms by API | `POST /{page}/leadgen_forms` | Page token | **Gap** (candidate) | — | See M14 |
| A28 | Notice a token revoked in Meta | Meta's deauthorize callback [unverified for BISU] | — | **Gap** | — | Today found only when a call fails with 190/102 or "Recheck tokens" |
| A29 | Send CRM stages back (Conversions API for CRM) | dataset + `POST /{dataset}/events` [unverified] | — | **Not planned** | — | Would let Meta optimize for quality leads (`Campaign.goal = better_quality`) |

**Totals:** 20 implemented (A1–A20), 1 partly (A23), 2 planned (A21, A22),
5 gaps (A24–A28), 1 not planned (A29).

---

## 4. Automation candidates

### Manual steps the API could do

| Manual step | Endpoint | Permission / token | Effort | Notes |
|---|---|---|---|---|
| M6 App webhook subscription | `POST /{app-id}/subscriptions` (`object=page`, `callback_url`, `verify_token`, `fields=leadgen`); `GET` to check | App access token (`app_id|app_secret`) | S: a management command run at deploy | Detail from search excerpts only (page not agent-readable) [unverified params]. The devtools MCP can do it too (`devtools_webhook_manage`) |
| M14 Lead forms | `POST /{page-id}/leadgen_forms` (questions, privacy policy, thank-you screen) | Page token; `pages_manage_ads`, `leads_retrieval` [unverified which] | M: a form template per project/language, admin action | Forms are reused by many ads |
| M19 "Reconnect after sharing" (part) | `GET /{business}/client_pages` on a schedule, warn when a Page isn't subscribed | BISU | S | Assets still need Meta's dialog when the system user lacks them; auto-subscribe only helps Pages it can already see |
| M22 Token health | scheduled `check_access` | BISU | S | The no-scheduler decision is about loading ad accounts; a token check is a different decision for the owner |
| Page subscription health (G2) | scheduled `GET /{page}/subscribed_apps` for Pages with live campaigns; re-`POST` when missing | Page token; `pages_manage_metadata` | S | Stops silent lead loss |
| Missed leads (A25) | `GET /{form}/leads?filtering=[time_created > last]` | BISU; `leads_retrieval` | M | Daily backfill through the same `InboundLead` dedupe |
| M1/M2 app creation | devtools MCP (`devtools_app_create`, `devtools_app_business_manage`) | developer | — | One-off; not worth code |

### Meta allows these only in the UI (stop trying)

| Step | Why |
|---|---|
| M16 Leads access (Lead Access Manager) | No API in Meta's docs (search 2026-12-18; decided 2026-12-18 in `campaigns/integrations/meta.py:243`) |
| M17 Sharing a broker's Page with our BM | `client_pages` can't be created by API [Meta doc] Client pages |
| M8 Business Verification | Done in Business Manager [Meta doc] BV |
| M4 FLfB configuration, M5 redirect URIs, M10 Live mode, M9 App Review | App Dashboard only [unverified: no API found] |
| M12 Housing non-discrimination certification | A business admin accepts it [Meta doc] SAC |
| M15 Choosing the business and assets in Meta's dialog | A person with full control of the business must approve [Meta doc] FLfB |

---

## 5. Permissions and app review

What the FLfB configuration asks for is set in Meta's App Dashboard; the
list in `.env.example:92-98` is our record of it. The code checks only
`ads_management` and `business_management` (`client.py:30`).

| Permission | Used for | In our config | Meta's access level for the dev app [Meta live] | Review / BV |
|---|---|---|---|---|
| `ads_management` | Build, pause, budget, refresh, account health, read ad fields of a lead (A4, A6, A12–A20) | Yes | Standard; advanced false. Prerequisite `pages_read_engagement` | `ONLY_BV`; needs 1 API call for testing |
| `business_management` | Read the business, its ad accounts and Pages (A3, A4, A6, A8) | Yes | Standard; advanced false | `ONLY_BV`; 1 API call |
| `leads_retrieval` | `GET /{leadgen_id}`, required for Page subscription per Meta (A9, A19) | Yes | Standard; advanced false; required by use case `MARKETING_API_LEADS_CAPTURE`. **With Standard only, Meta reads only leads submitted by people with a role on the app** (error 3, "Apps in dev mode should only access leads submitted from App special roles", seen 2026-12-18): real leads need Advanced Access (G17) | `ONLY_BV` |
| `pages_show_list` | List Pages (A8); prerequisite of the other Page permissions | Yes | Standard; advanced false | `ONLY_BV` |
| `pages_manage_ads` | Lead forms, ads on the Page, reading all lead data (A11, A12, A19) | Yes | Standard; advanced false | `ONLY_BV`; 1 API call |
| `pages_manage_metadata` | `POST /{page}/subscribed_apps` (A9) | Yes | Standard; advanced false; optional in the leads use case | `ONLY_BV`; 1 API call |
| `pages_read_engagement` | Required by Meta for Page subscription and for retrieving leads; prerequisite of `ads_management` | **No — missing** (G1) | Standard; advanced false; required by all 4 ads use cases | `ONLY_BV`; 1 API call |
| Marketing API Access Tier (feature) | Higher Marketing API rate limits | n/a (feature) | Standard; advanced false | `ONLY_BV`; **500** API calls for testing |
| `instagram_basic` | Maybe for Instagram placements as `instagram_user_id` | No | not checked | [unverified] whether a Page-linked Instagram account needs it |
| `ads_read` | Would cover insights (A24) | No | — | Only if A24 is built |

**Current state (2026-12-18, dev app):**

- App in **Live mode**, use model "for its own business only". The MCP
  won't request Advanced Access for that model: it must be done in App
  Review in the App Dashboard [Meta live].
- **Business Verification not passed** (`business_verification_passes:
  false`). Every permission's only requirement is BV (`ONLY_BV`) [Meta live].
- **No App Review submissions**; no privileges listed [Meta live].
- Privacy policy and terms URLs are placeholders (`https://example.com/`) [Meta live].

**Is Advanced Access needed?** Meta: "To serve businesses that you do not
own or manage, your app must be approved for Advanced Access" [Meta doc]
FLfB. Platform BMs are ours. Broker Pages are owned by the broker's business
but shared with ours. See open question Q1.

---

## 6. Gaps, risks and open questions

### Gaps and risks

| # | What | Why it matters | Source |
|---|---|---|---|
| G1 | **`pages_read_engagement` is missing** from the FLfB permission list | Meta lists it as required for `subscribed_apps` and for retrieving leads, and as a prerequisite of `ads_management`. Page subscription or lead reads may fail in prod | [Meta doc] Lead webhooks, Retrieving; [Meta live] `ads_management` prerequisite; [code] `.env.example:94-97` |
| G2 | **A Page unsubscribed after the build** is never noticed | Someone removes the app in Page settings, or the Page leaves the BM: Meta sends nothing, leads stop silently | [code] `build.py:505` checks only at build time |
| G3 | **No backfill of missed leads** | An outage or G2 loses leads for good; Meta offers bulk read | [Meta doc] Retrieving "Bulk Read"; A25 |
| G4 | `check_access` doesn't check `leads_retrieval` or the Page permissions | A token without them connects fine, then lead reads fail later | [code] `client.py:30`, `:138` |
| G5 | **Lead Ads Testing Tool leads are organic** (no ad, no `adset_id`) | They always wait in staging, never route. The guide says they route "like real ones" | [Meta doc] Testing ("organic leads that are not associated with any ad"); [repo doc] `INTEGRATION_GUIDE.md:378-381`, `:406-407`; [code] `leads/parsers.py:89` |
| G6 | **Housing certification** (`2859024`) isn't in any checklist, and the build doesn't read `issues_info` | Ads built fine but never deliver; staff see nothing | [Meta doc] SAC "Troubleshooting"; [code] `build.py:708` |
| G7 | Targeting sends Egypt + interests only; the preset's `geo_targeting` and `lookalike_source` are dropped | Under `HOUSING` lookalikes are not allowed anyway, and radius ≥15 km applies in some regions. The SRS brief still lists `lookalike_source` | [Meta doc] SAC "Audience changes"; [code] `build.py:389-399`; [repo doc] SRS §4.1 brief |
| G8 | Interests are matched by exact name only; under `HOUSING` "supported interests have to be part of a previously approved list" | Some preset interests may be refused with a hard error | [Meta doc] SAC; [code] `client.py:322-327` |
| G9 | `fetch_lead` tries every BM's token for every lead | With many BMs, each lead costs several calls; Meta's lead rate limit is 200 × 24 × leads in the last 90 days per Page | [code] `campaigns/integrations/meta.py:334-350`; [Meta doc] Retrieving "Rate Limits". Fix idea: map Page ID (in the webhook's `entry.id`) to BM |
| G10 | Pages, forms and name lookups read one page of 100, no pagination | A BM with >100 Pages or forms misses some | [code] `client.py:207-209` |
| G11 | Revocation is found only on the next failing call or "Recheck tokens" | Leads fail (3 retries, then stay failed) until someone reconnects | [code] `sync.py:143`, `campaigns/integrations/meta.py:258` |
| G12 | `META_EGP_PER_USD` is a hand-set secret | Wrong spend on EGP accounts if stale | [code] `.env.example:87-91` (TODO) |
| G13 | Dev app config is tied to an ngrok host (domain, redirect URI, webhook) | Prod needs its own values (M3, M5, M6) | [Meta live] |
| G14 | Spend isn't read from Meta (insights) | The daily charge on actual spend (FR-8.7) needs it | ROADMAP §7; A24 |
| G15 | Conversions API / datasets not used | Meta can't optimize on lead quality (`better_quality` goal) | [code] none; FLfB mentions datasets for CAPI |
| G16 | Broker-side steps (share Page, Leads access) are explained nowhere a broker sees | Own-account campaigns can't build or receive leads until the broker does them | M16, M17; `/portal/pages/` has no instructions |
| G17 | **`leads_retrieval` has Standard Access only** | Every lead from someone without a role on the app fails with Meta error 3 and stays `failed`; no real customer's lead can be read until Advanced Access is approved in App Review (business verification required) | [Meta live] `leads_retrieval` standard true, advanced false; [Meta doc] Access Levels; server log 2026-12-18 |

### Docs out of step with the code

| Doc | What's stale |
|---|---|
| `docs/INTEGRATIONS.md:5-7` | "no call to Meta or Google exists yet" — `MetaClient` makes many |
| `docs/INTEGRATIONS.md:28` | "Every channel uses `ManualClient`" — Meta uses `MetaClient` when `META_APP_ID` is set (`settings.py:411`) |
| `docs/INTEGRATIONS.md:66-69` | "no field holds [tokens] today" — `BusinessManager.token_ciphertext` does |
| `docs/INTEGRATION_GUIDE.md:24`, `:50-54` | Says "YOU WRITE THIS" / tasks left — done |
| `docs/INTEGRATION_GUIDE.md:114-189` | Skeleton uses `META_ACCESS_TOKEN`, `META_GRAPH_VERSION` v23.0, plain `requests`, "requests is not installed" — none is true |
| `docs/INTEGRATION_GUIDE.md:98` | Example error "renew META_ACCESS_TOKEN" |
| `docs/INTEGRATION_GUIDE.md:406-407` | Testing Tool leads routed "like real ones" — they are organic (G5) |
| `docs/INTEGRATION_GUIDE.md:217-221` | Lists only `leads_retrieval`, `pages_manage_metadata`; not `pages_read_engagement` |
| `docs/ROADMAP.md` §7 | "Reading spend and account health from Meta automatically" out of scope — health is built |
| `docs/ROADMAP.md` §5.3 | "reading leads needs App Review" — the dev app has standard access and needs only BV for advanced [Meta live] |
| `docs/SRS.md` §6.1 | "Meta Marketing API (v25/v26)", `GET /v25.0/…` — code uses v27.0 |
| `docs/SRS.md` §8.3 (Q24) | "Staff mark accounts disabled by hand until the Meta check exists" — it exists |
| `docs/DEPLOY.md` | No Meta setup at all; the production checklist above should be linked from it |

### SRS edge cases that touch Meta

| Case | What happens today | Source |
|---|---|---|
| Own-account build on a broker's Page | Needs the Page in the BM's `client_pages` (broker shares it), the `ConnectedAccount` verified with the right `external_id`, and a Reconnect so the system user has the Page. Instagram accounts match on `instagram_business_account` | [code] `build.py:232-250`; FR-4.4, FR-7.2 |
| Leads access on broker Pages | Only the broker's business admin can allow our app; we can't. Without it: no webhook, and 100/33 or 10/200 on fetch with the Leads access hint | [code] `campaigns/integrations/meta.py:243-255`; [Meta doc] Retrieving "Note" |
| Token expiry / revocation | BISU tokens never expire by default (configuration "Never"). Revoked when the app is removed from Connected apps or the system user is deleted. 190/102 → token invalid, BM skipped until Reconnect | [Meta doc] FLfB "Comparison"; [code] `client.py:34-37` |
| Page unsubscribed after the build | Not detected (G2) | — |
| Housing rules | `HOUSING` + `EG`; no age, gender, zips; Advantage+ audience off. Meta enforces audience rules "with a hard error". Certification per BM (G6) | [code] `client.py:98`, `:287-320`; [Meta doc] SAC; FR-5.14 |
| Ad account disabled (FR-6.12) | Every 15 min `account_status`; not 1 → halt + relaunch tasks; leads wait in staging | [code] A20 |
| Spend above the daily cap (Meta up to 75% on a day) | Handled in billing rules, not by Meta calls | SRS §8.1 (Q16) |
| Unknown ad set (staging) | Lead waits as `unmapped`; delivered when a campaign with that ID is recorded | [code] `leads/services.py:262` |

### Open questions

| # | Question | Who answers |
|---|---|---|
| Q1 | Does LeadsHub need **Advanced Access** for its permissions? Meta requires it "to serve businesses you do not own or manage". Our BMs are ours; broker Pages are shared to ours. And can a BISU token come from a BM that also **owns the app** (Meta says the app's portfolio "needs to be separate" from the client's)? Test in prod with a BM that isn't the app owner, or ask Meta | Platform, with Meta / App Review |
| Q2 | One Meta app per environment (dev on ngrok, prod)? Webhook callback and redirect URIs are per app, so sharing one app means changing them by hand | Platform |
| Q3 | Should a schedule check Page subscriptions (G2) and token health (G11)? The 2026-12-15 decision forbids scheduled ad-account loading only | Owner |
| Q4 | Is `instagram_basic` (or another Instagram permission) needed for Instagram placements through `instagram_user_id`? [unverified] | Platform (test in prod) |
| Q5 | Does `leadgen_update` (subscribed on the dev app) carry anything we need? The parser drops it | Platform |
| Q6 | Who tells brokers to share their Page and allow our app in Leads access, and where (portal page, email, onboarding call)? | Business |
| Q7 | Should we send CRM stages back to Meta (Conversions API for CRM) for the `better_quality` goal? | Business |

### What I couldn't confirm

Everything tagged [unverified] above. In short:
- Most click paths inside Meta's UIs. Meta's developer docs don't spell
  them out.
- No App Dashboard links. No docs URL was verified for the app's own pages.
- Whether FLfB configurations, redirect URIs, Live mode and App Review have
  any API. None was found.
- The exact parameters of `POST /{app-id}/subscriptions`. That page isn't
  agent-readable, so only search excerpts were seen.
- Whether Meta has APIs to create businesses or ad accounts for us.
- Which permission Meta checks on `GET /{page}/leadgen_forms`.
- Whether Instagram placements need an Instagram permission.
- Whether a deauthorize callback fires for business integration system-user tokens.
- The fields of an insights call.
