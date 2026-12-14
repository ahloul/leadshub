# Meta Integration on adops: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On `feat/meta_campaigns_revisited` (master `82625f9`), make `adops` the only home of Business Managers and ad accounts. Plug the Meta SDK code from US-META-01 and US-META-02 (`feat/meta-campaigns`, `d66645f`) into master's integration contract: `campaigns.integrations.base.AdPlatformClient`.

**Architecture:**
- `adops.BusinessManager` gains the Facebook Login token. `adops.AdAccount` gains `currency`.
- `ad_channels` keeps only Meta-specific code: the SDK client, token encryption, the Facebook Login exchange, the build engine and its `MetaLaunch` record. Its own account models are deleted.
- A new `campaigns/integrations/meta.py: MetaClient` implements `launch`, `pause`, `resume`, `end`, `account_health` and `fetch_lead` on top of that code.
- The build is started from the review task page, as `docs/INTEGRATIONS.md:76-85` prescribes. The result is recorded with `record_platform_campaign`.

**Tech Stack:** Django 5.2, djust 1.3.6, facebook-business SDK, django-q2, PostgreSQL. Tests run in Docker:
`docker compose -f docker-compose-dev.yml --profile test run --rm -T test python manage.py test <labels>`

**Spec:** `docs/INTEGRATIONS.md`, `docs/INTEGRATION_GUIDE.md`, `campaigns/integrations/base.py` (master). The behaviour is ported from `feat/meta-campaigns:docs/superpowers/specs/2026-11-18-meta-campaign-launch-design.md` and `…-2026-11-20-meta-launch-settings-design.md`.

**Decisions made (2026-12-14):**
- There is no real data in the `ad_channels` tables, so they are dropped, not copied.
- Connect with Facebook stores the token only. Staff add each ad account in the adops admin.
- `pause`/`resume`/`end` live in `MetaClient` only, with no buttons yet.

## Global Constraints

- Leave master's own behaviour unchanged: manual "Create campaign", pools, relaunch tasks, `check_health`, lead routing. With `AD_PLATFORM_CLIENTS = {}`, everything works exactly as on master.
- Every Meta call goes through `ad_channels/meta_ads/client.py` (the SDK). Do **not** add `requests` or `META_ACCESS_TOKEN` (the guide's skeleton). Tokens come from `adops.BusinessManager`.
- When a model with permissions is removed, remove its permission names from `accounts/roles.py` in the same task. Otherwise `sync_role_groups` (`accounts/roles.py:407`) silently creates no roles.
- Never edit an applied migration. Add new ones: `adops 0003`, `ad_channels 0003`, `ad_channels 0004`.
- Spend cap: `campaign.platform_budget_usd` (ROADMAP Q2), never `campaign.budget_usd`.
- Never send age or gender targeting (FR-5.14). Never put a token in a message, log or page (`meta_ads.client.scrub`).
- Translations: run `makemessages -l ar` and fill in the new strings. Never copy `.po`/`.mo` files between branches.
- Commits: conventional, citing US-META-01/02 and FR/Q IDs, with no Co-Authored-By.

## Review Focus

1. **The token stops working** (expired, or the Business Manager was removed): `account_health` must return None, not `"disabled"`. Otherwise every account halts. Test in Task 5.
2. **`fetch_lead` when no Business Manager token can read the lead:** raise `IntegrationError` with no token in the message. The lead is retried and isn't lost. Test in Task 5.
3. **A build is recorded on Meta, then `record_platform_campaign` fails** (the account turned unhealthy, or the ID is taken): pause it on Meta. The request stays awaiting, and the next "Build on Meta" resumes the build. Test in Task 7.
4. **A dark-page (poolable) request built on Meta** opens a new `CampaignPool` on the built ad set. Joining an existing pool still uses the manual path. Test in Task 7.
5. **An ad account added in adops whose Business Manager has no valid token, or which isn't in that Business Manager:** the form refuses it with a clear message. Test in Task 3.

---

### Task 0: Environment (about 10 minutes)

- [ ] **Step 1:** Run `docker compose -f docker-compose-dev.yml build test`. Expected: `pip show djust` → 1.3.6 in the test container. The image still has 1.2.8.
- [ ] **Step 2:** Run `showmigrations ad_channels` against the dev database. If `0003_metalaunch` / `0004_launch_settings` from the old branch show `[X]`, reset the dev database (`createdb` after dropping it, or remove the compose volume) and run `make docker-migrate` / `seed_demo`. There is no real data.

### Task 1: The token on `adops.BusinessManager`, and currency on `AdAccount` (about 45 minutes)

**Files:**
- Modify: `adops/models.py`
  - `BusinessManager`: add `token_ciphertext` (Text, blank, not editable), `token_hint` (4), `token_status` (`TokenStatus`: none / valid / invalid, default none), `token_checked_at`, `token_error`.
  - Add the methods `set_token(token)`, `get_token() -> str`, `masked_token`, `has_valid_token` (logic from `ad_channels.models.MetaBusinessManager`, using `ad_channels.crypto`).
  - Add a `UniqueConstraint(fields=["external_id"], condition=~Q(external_id=""), name="unique_business_manager_id")`.
  - `AdAccount`: add `currency` (`CharField(3, blank=True)`).
- Create: `adops/migrations/0003_meta_connection.py` (`makemigrations adops`)
- Test: `adops/tests.py`, porting `ad_channels/tests.py: TokenStorageTests`

**Interfaces:**
- Produces: `BusinessManager.set_token(token: str) -> None`, `.get_token() -> str` (raises if none), `.has_valid_token: bool`, `BusinessManager.TokenStatus`, `AdAccount.currency: str`.

- [ ] **Step 1:** Port `TokenStorageTests` against `adops.BusinessManager`: the stored ciphertext isn't the token, `get_token` round-trips it, `token_hint` is the last 4 characters, and `str(bm)`/`repr` never contain the token.
- [ ] **Step 2:** Run `adops.tests`. Expected: FAIL.
- [ ] **Step 3:** Add the fields and methods, and generate the migration. In the admin, the token fields are read-only (`BusinessManagerAdmin.readonly_fields`), and the list adds a token badge.
- [ ] **Step 4:** Run `adops.tests` and `makemigrations --check --dry-run`. Expected: PASS, no changes.
- [ ] **Step 5:** Commit `feat(adops): Business Managers keep their Meta token; ad accounts their currency (US-META-01, FR-6.10)`

### Task 2: Connect with Facebook on the adops Business Managers admin (about 1.5 hours)

**Files:**
- Modify: `ad_channels/meta_ads/sync.py`. Keep `client_for(token)`, `exchange_code`, `check_token`. Rewrite `connect_business(...)` and `recheck_token(bm)` to work on `adops.BusinessManager` through the adops service below. Delete `sync_business_manager` and `_moves_here` (no account sync).
- Modify: `adops/services.py`. Add `store_meta_token(*, business_id: str, name: str, token: str, expected=None, may_replace) -> tuple[BusinessManager, bool]`, which does the `select_for_update` / create / replace logic now in `sync.connect_business`.
- Modify: `adops/admin.py`. Move the connect/callback URLs, views and "Connect / Reconnect with Facebook" actions from `ad_channels/admin.py:87-300` into `BusinessManagerAdmin`. The add page sends people to Connect, as in US-META-01. Add a `recheck_tokens` action.
- Test: `adops/tests.py`, porting `ConnectBusinessTests`, `ConnectViewTests`, `ExchangeCodeTests`, `RecheckTokenTests` and the `FakeMeta` helper (into `adops/test_utils.py`, or `ad_channels/test_utils.py` if shared with Task 6).

**Interfaces:**
- Consumes: Task 1's token methods.
- Produces: `ad_channels.meta_ads.sync.connect_business(code, redirect_uri, *, expected=None, may_replace=...) -> tuple[adops.BusinessManager, bool]`, `recheck_token(bm: adops.BusinessManager) -> None`.

- [ ] **Step 1:** Port the four test classes. The URL names change to `admin:adops_businessmanager_connect` / `_connect_callback`. A reconnect with a different business changes nothing. A token is never shown.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Move and rewrite.
- [ ] **Step 4:** Run `adops.tests ad_channels.tests`. Expected: the ported tests pass. The old `ad_channels` connect tests are deleted in Task 4.
- [ ] **Step 5:** Commit `feat(adops): connect a Business Manager with Facebook Login (US-META-01, FR-6.10)`

### Task 3: Adding a Meta ad account is checked against Meta (about 45 minutes)

**Files:**
- Modify: `adops/admin.py` (the `AdAccountAdmin` add form's `clean()`, for `channel == "meta"`)
- Modify: `ad_channels/meta_ads/sync.py`. Add `describe_ad_account(bm, external_id: str) -> AdAccountInfo`, using `MetaClient.list_ad_accounts(bm.external_id)`. It raises `SyncError` with a staff-readable message when the token is missing or invalid, Meta fails, or the account isn't in that Business Manager.
- Test: `adops/tests.py`

**Interfaces:**
- Produces: `describe_ad_account(...)`. The form fills `name` (if empty) and `currency` from it.

- [ ] **Step 1:** Tests:
  - `test_meta_account_must_belong_to_the_business_manager`
  - `test_meta_account_needs_a_connected_business_manager`
  - `test_meta_account_takes_name_and_currency_from_meta` (`currency == "EGP"` from the fake)
  - `test_google_account_is_not_checked`
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3:** Implement. **Step 4:** Run `adops.tests`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(adops): a Meta ad account is checked against its Business Manager (US-META-01, FR-6.10)`

### Task 4: Remove `MetaBusinessManager` and `MetaAdAccount` (about 45 minutes)

**Files:**
- Delete: `ad_channels/admin.py` (its content moved in Task 2), both models in `ad_channels/models.py`, the old tests in `ad_channels/tests.py` (`SyncTests`, `LaunchAvailabilityTests`, `DeleteTests`, `ManualAdAccountTests`, `AccessTests`, `ListViewTests`, and the classes ported in Task 2). Keep `MetaErrorTests`.
- Create: `ad_channels/migrations/0003_remove_meta_accounts.py` (`makemigrations ad_channels`: two `DeleteModel`s)
- Modify: `accounts/roles.py:175-184` (remove the 8 `ad_channels.*` permission names; the matching `adops.*` ones are already listed), `leadshub/navigation.py:117-123` (remove the "Meta ads" section)
- Test: `accounts.tests.RoleMatrixTests`, `leadshub.tests`

- [ ] **Step 1:** Delete, edit and generate the migration.
- [ ] **Step 2:** Run the full suite and `manage.py check`. Expected: PASS. In particular, `RoleMatrixTests.test_every_role_group_exists_with_exactly_its_permissions` passes for all 8 roles, proving the groups are still created.
- [ ] **Step 3:** Run `grep -rn "MetaBusinessManager\|MetaAdAccount\|metabusinessmanager\|metaadaccount" --include=*.py --include=*.html . | grep -v migrations/`. Expected: no output.
- [ ] **Step 4:** Commit `refactor(ad_channels): Business Managers and ad accounts live in adops only (US-META-01)`

### Task 5: `MetaClient` with `account_health` and `fetch_lead` (about 1.5 hours)

**Files:**
- Create: `campaigns/integrations/meta.py: class MetaClient(AdPlatformClient)`
- Modify: `ad_channels/meta_ads/client.py`. Add `account_status(account_id: str) -> int` and `get_lead(lead_id: str) -> dict`. `get_lead` asks for `fields="id,created_time,ad_id,adset_id,campaign_id,form_id,is_organic,field_data"`.
- Modify: `leadshub/settings.py`: `AD_PLATFORM_CLIENTS = {"meta": "campaigns.integrations.meta.MetaClient"} if META_APP_ID else {}`
- Test: `campaigns/tests.py` (or `campaigns/tests/test_meta.py`), patching `ad_channels.meta_ads.sync.client_for` with the fake

**Interfaces:**
- Consumes: `adops.BusinessManager.get_token()` / `.has_valid_token`, `MetaError(token_rejected=…)`.
- Produces: `MetaClient.account_health(account) -> "healthy" | "disabled" | None` and `MetaClient.fetch_lead(lead_id) -> dict`, both raising `IntegrationError`.

**Token for `fetch_lead`:** try each Business Manager that `has_valid_token`, oldest first, and return the first success. If all fail, raise `IntegrationError` naming how many were tried. (Veto this here if one fixed token is preferred.)

- [ ] **Step 1:** Tests:
  - `account_status` 1 → `"healthy"`; 2 or 101 → `"disabled"`.
  - A Business Manager without a valid token → None (Review Focus 1).
  - `MetaError` → `IntegrationError`, with no token in the message.
  - `fetch_lead` returns the JSON unchanged and requested `adset_id`.
  - All tokens failing → `IntegrationError` (Review Focus 2).
  - End to end: a signed webhook plus the fake → a `Lead` in the right office (copy `leads/tests.py: WebhookTests`' setup).
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3:** Implement. **Step 4:** Run `campaigns.tests leads.tests adops.tests`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(integrations): MetaClient reads leads and ad account health (FR-7.6, FR-6.12, ROADMAP Q24)`

### Task 6: The build engine on adops accounts; `launch`/`pause`/`resume`/`end` (about 2 hours)

**Files:**
- Copy from `feat/meta-campaigns`, then adapt:
  - `ad_channels/meta_ads/client.py` (the build methods `list_pages` … `read_launch`)
  - `ad_channels/test_utils.py` (`FakeMetaLauncher`)
  - `MetaLaunch` into `ad_channels/models.py`
  - `ad_channels/services.py` → **`ad_channels/build.py`**. Keep `LaunchSettings`, `default_settings`, `settings_errors`, `build_options`, `build`, `discard_build`, `meta_minor_units`, and the `_set_status` / `change_budget` / `refresh` internals.
- Change, compared with the branch:
  - `MetaLaunch.ad_account` → `ForeignKey("adops.AdAccount", on_delete=PROTECT)`
  - `MetaLaunch.currency` taken from `AdAccount.currency`
  - The token comes from `ad_account.business_manager.get_token()`
  - Remove `_require(actor)` and the `LAUNCH` capability: the caller checks the person
  - Remove `_ready_task` / `record_deployment` / `mark_live` from `build`: it ends by activating and returning the launch
  - Budget default and maximum → `campaign.platform_budget_usd` (lines 98, 128, 676 on the branch)
  - `_available_account` → `adops.selectors.usable_account("meta", id)` with a valid token
- Create: `ad_channels/migrations/0004_metalaunch.py` (`makemigrations`, one migration with every field)
- Modify: `campaigns/integrations/base.py`. Extend `launch(campaign, *, ad_account, **options)` and document the Meta options `page_id`, `lead_form_id`, `settings`. Add the class attribute `builds_on_network = False`.
- Modify: `campaigns/integrations/meta.py`:
  - `builds_on_network = True`
  - `launch(...) -> str`: the ad set ID, via `build.build`; `LaunchError` → `IntegrationError`
  - `pause` / `resume` → `set_status` PAUSED / ACTIVE
  - `end` → ARCHIVED. No `Campaign.status` change here (base.py rule).
- Test: `ad_channels/tests_launch.py`, ported to the engine. Drop the page and handler tests; Task 7 covers the page.

**Interfaces:**
- Produces:
  - `MetaClient.launch(campaign, *, ad_account: adops.AdAccount, page_id: str, lead_form_id: str, settings: LaunchSettings | None = None) -> str`
  - `MetaClient.pause(campaign)`, `resume(campaign)`, `end(campaign)`
  - `ad_channels.build.build_options(campaign, *, ad_account=None, page_id="") -> BuildOptions`
  - `ad_channels.build.discard_build(campaign) -> None`
  - `ad_channels.build.existing_launch(campaign) -> MetaLaunch | None`

- [ ] **Step 1:** Port the engine tests:
  - build, resume after a failure, discard, interests skipped, video wait, the EGP rate locked at the first build
  - `test_budget_is_capped_at_the_platform_cap` (broker 116.00 → default 100.00; 100.01 refused)
  - `pause`/`resume`/`end` send PAUSED/ACTIVE/ARCHIVED and never change `Campaign.status`
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3:** Copy and adapt, then generate the migration. **Step 4:** Run `ad_channels`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(integrations): MetaClient builds, pauses, resumes and ends campaigns on adops accounts (US-META-02, FR-6.10, FR-5.14, ROADMAP Q2)`

### Task 7: "Build on Meta" on the review task page (about 2 hours)

**Files:**
- Modify: `reviews/services.py`:
  - Add `build_on_network(*, actor, task_id, ad_account, page_id, lead_form_id, settings=None, now=None) -> ReviewTask`. It runs the same checks as `create_campaign` (`_require_decider`, `awaiting_deployment`), then `client_for(channel).launch(...)`, then `record_platform_campaign(..., external_id=<returned id>, network_campaign_id=launch.meta_campaign_id)`, then sets `deployed_by` / `deployed_at`. If recording fails, it calls `client.pause(campaign)` and re-raises (Review Focus 3).
  - Add `discard_network_build(*, actor, task_id)`.
  - `create_campaign` refuses, with `code="meta"`, a request that already has a build (`ad_channels.build.existing_launch`).
- Modify: `reviews/views.py`. `ReviewTaskView` gets the handlers `choose_meta_account`, `choose_meta_page`, `choose_meta_form`, `build_on_meta`, `discard_meta_build`, each `@live.permission_required(REVIEW)`, with the form logic from the branch's `MetaCampaignView`. The context adds `can_build = can_deploy and client_for(channel).builds_on_network and not joining a pool`.
- Create: `reviews/templates/reviews/_meta_build.html` (from the branch's `ad_channels/templates/ad_channels/campaign.html` build section), included in `task.html` next to "Create campaign". Keep it responsive, with RTL logical classes and `dark:` variants.
- Test: `reviews/tests.py`

**Interfaces:**
- Consumes: Task 6's `launch`, `build_options`, `discard_build`, `existing_launch`; `campaigns.services.record_platform_campaign`.

- [ ] **Step 1:** Tests:
  - `test_build_on_meta_records_the_platform_campaign`: `pc.external_id == launch.meta_adset_id`, `pc.ad_account == account`, `pc.budget_cap_usd == campaign.platform_budget_usd`, campaign `LIVE`
  - `test_a_lead_for_the_built_adset_reaches_the_office` (Review Focus, end to end)
  - `test_failed_recording_pauses_on_meta` (Review Focus 3)
  - `test_dark_page_build_opens_a_pool` (Review Focus 4)
  - `test_create_campaign_refused_once_a_build_exists`
  - `test_only_the_decider_may_build`, with a role without `review_campaign_tasks` refused via `send_event`
  - `test_build_form_hidden_with_the_manual_client`
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3:** Implement. **Step 4:** Run `reviews.tests ad_channels leads.tests leadshub.tests`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(reviews): build an approved Meta request from its task page (US-META-02, FR-6.10, FR-7.6, ROADMAP Q30)`

### Task 8: Settings, translations, docs, full check (about 45 minutes)

**Files:**
- `.env.example`: `META_EGP_PER_USD`, and the 4-line Business Manager comment master dropped
- `leadshub/settings.py`: `META_EGP_PER_USD`
- `locale/ar/LC_MESSAGES/django.po` (regenerated)
- `CLAUDE.md`: rewrite the `ad_channels` bullet and add the `adops` token note
- `docs/INTEGRATIONS.md` / `docs/INTEGRATION_GUIDE.md`: `MetaClient` exists; tokens come from Business Managers, not `META_ACCESS_TOKEN`
- Copy `docs/superpowers/specs/*` and `plans/*` from the branch, adding a note at the top that they're superseded by this plan

- [ ] **Step 1:** `makemessages -l ar`. Fill in the Arabic, reusing the branch's `.po` translations for identical strings. Then `compilemessages`.
- [ ] **Step 2:** Run the full suite, `manage.py check` and `makemigrations --check`. Expected: PASS; only `djust.C401` and the ngrok `S004` from `.env`.
- [ ] **Step 3:** In the browser:
  - As `platform`: connect a Business Manager (or check the "not configured" message) and add an ad account.
  - As `buyer`: approve a Meta request and build it with the fake client, in `/en/` and `/ar/`, at phone and laptop widths.
- [ ] **Step 4:** Commit `docs: Meta integration on adops; Arabic labels (US-META-01, US-META-02)`

## Not in this plan

- Buttons to pause or change the budget on a live Meta campaign (decided: `MetaClient` only).
- Automatic relaunch through `launch` from relaunch tasks (`docs/INTEGRATIONS.md:117`).
- The office's own pages through OAuth (`connect_url`).
