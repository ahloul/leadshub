# Connecting a Business Manager must load its ad accounts

> **For a new session:** read this whole file first. It explains a problem
> found on 2026-12-15 and the fix. **Built on 2026-12-15, uncommitted,
> waiting for the owner's review.** The owner's answers are in section 6.
> Commit nothing until the owner has reviewed the change.

## 1. The problem in one paragraph

A media buyer approved a Meta campaign request (review task 6), then tried
**Build on Meta** on the task page. The form said: *"No Meta ad account is
ready. Connect a Business Manager with Facebook and add its ad accounts."*
The Business Manager **was** connected. But connecting it saved only its
token and none of its ad accounts, so LeadsHub knows of no ad account it
can use. Connecting should also load the business's ad accounts. It did on
the old branch. The behavior was lost when the work moved onto master's
`adops` app.

## 2. Background: how the pieces fit

Three things must exist before **Build on Meta** can offer an ad account:

```
Business Manager (adops.BusinessManager)      ← the company's account on Meta
   │  has a token? ── set by "Connect with Facebook" in the admin
   │
   └── Ad accounts (adops.AdAccount)          ← where ads run and money is spent
          each one: external_id "act_…", health "healthy"/"disabled"
```

**Build on Meta** (`ad_channels/build.py`, `_usable_accounts()`) offers an
ad account only when **all** of these are true:

1. its channel is `meta`;
2. its health is `healthy`;
3. its Business Manager has a **valid token**. LeadsHub calls Meta with
   that token, so without one it can't build anything.

The token comes only from **Connect / Reconnect with Facebook** in the
admin (Ad accounts → Business Managers). Facebook Login for Business gives
LeadsHub a system-user token for that business. It is stored encrypted on
`BusinessManager` (`token_ciphertext`, `token_status`).

## 3. What the dev database showed (2026-12-15)

| Business Manager | Meta ID | Token | Ad accounts in LeadsHub |
|---|---|---|---|
| LeadsHub BM 1, 2, 3 | 1000000000001–3 | **none** (demo data from `seed_demo`) | 14 demo accounts `act_10293847xx` |
| **3erfan Plus** | 483043267861493 | **valid** (connected by the owner) | **0** |

- The demo accounts fail rule 3: their managers have no token. They're
  fake, so Meta couldn't build on them anyway.
- The real connected manager fails because it has no accounts at all.
- Result: no account passes all three rules, hence the message.

The buyer's sidebar does show **Ad accounts**, but collapsed; click it to
open. A Media Buyer can only *view* ad accounts. Adding them is for the
Platform Admin (`accounts/roles.py`, `_AD_ACCOUNTS_CHANGE`).

## 4. Why the accounts are missing (the cause)

- **The owner's rule** (saved 2026-11-13, see the memory note
  `meta-ad-accounts-no-scheduler`): the Platform Admin gets ad accounts in
  exactly two ways, **typed in by hand** or **Connect/Reconnect with
  Facebook, which loads every ad account of the business**. No cron job, no
  background task, no "Sync" button (the owner removed the Sync button on
  2026-11-16).
- **The old branch** (`feat/meta-campaigns`) followed it:
  `ad_channels/meta_ads/sync.py` loaded every owned and shared account of
  the business into its own `MetaAdAccount` model right after connecting.
- **The port** (branch `feat/meta_campaigns_revisited`, plan
  `docs/superpowers/plans/2026-12-14-meta-on-adops.md`, Task 2, commit
  `54ab713`) moved Business Managers and ad accounts onto master's
  `adops` models. It deleted the account loading and changed the success
  message to *"Connected %(bm)s. Add its ad accounts under Ad accounts."*,
  so the admin has to type each account in by hand. That broke the
  owner's rule, and nobody flagged it at the time.

The SDK call that lists a business's ad accounts still exists and is
unused: `ad_channels/meta_ads/client.py`, `MetaClient.list_ad_accounts(
business_id) -> list[AdAccountInfo]`. It returns owned accounts first,
then accounts shared with the business. Each `AdAccountInfo` has `id`
(`act_…`), `name`, `status` (Meta's `account_status`, 1 = active),
`ownership` (`OWNED` / `SHARED`) and `currency`.

## 5. The fix

After **Connect** or **Reconnect with Facebook** saves the token, load the
business's ad accounts into `adops.AdAccount`, then say how many were added
and updated.

### Where the code goes

| Piece | File | What |
|---|---|---|
| The rule (writes) | `adops/services.py` | New `load_meta_ad_accounts(manager, accounts, *, now=None) -> LoadResult(created, updated, skipped)`. It takes the list from Meta and creates or updates `AdAccount` rows, in one transaction with `select_for_update`. adops owns its models, so the writes live here (as `store_meta_token` does). |
| The Meta call | `ad_channels/meta_ads/sync.py` | New `load_ad_accounts(manager) -> LoadResult`. It calls `client_for(manager.get_token()).list_ad_accounts(manager.external_id)`, then the adops service. A rejected token (`error.token_invalid`) is marked invalid through `adops_services.record_token_check`. Other Meta errors raise `SyncError` with Meta's message, token scrubbed. |
| The admin | `adops/admin.py`, `_finish_connect` | After `meta_sync.connect_business(...)` succeeds, call `meta_sync.load_ad_accounts(connected)`. Success message: *"Connected %(bm)s: %(created)d ad accounts added, %(updated)d updated."* If loading fails, **keep the token** and show a warning: *"Connected %(bm)s, but its ad accounts couldn't be loaded: %(reason)s. Reconnect to try again."* |
| Translations | `locale/ar/LC_MESSAGES/django.po` | Arabic for the new messages; remove the old "Add its ad accounts under Ad accounts." message. |
| Docs | `CLAUDE.md` (the adops "Meta tokens" bullet), `docs/INTEGRATION_GUIDE.md` | Say that connecting loads the accounts. |

### Rules for each account Meta returns (the proposal; section 6 asks to confirm)

1. **Not in LeadsHub yet:** create an `AdAccount` with channel `meta`, the
   `external_id`, `name` (cut to 100 characters, the field's length),
   `currency`, `business_manager` = this manager, and health
   `healthy` if Meta's status is 1, otherwise `disabled`.
2. **Already under this manager:** update `name` and `currency`. **Don't
   change health:** the 15-minute health check (`adops.services.check_health`
   → `MetaClient.account_health`) and the admin's "disable" action own it,
   and disabling halts campaigns and opens relaunch tasks.
3. **Already under another manager, or typed in with no manager:** this
   business moves it here only if it **owns** the account (`OWNED`), or if
   the account has no manager. A business it's only *shared* with leaves
   it where it is (counted as `skipped`). This is the old branch's rule
   (`_moves_here`).
4. **In LeadsHub but no longer returned by Meta:** leave it alone. adops
   has no "removed" flag. The health check marks it disabled if Meta
   disables it.
5. Never touch Google accounts. Never delete anything.

### Tests (write each first and watch it fail; Meta is never called)

Use `ad_channels/test_utils.py`: `FakeMeta` already supports
`list_ad_accounts` (`self.accounts[business_id] = [account(...)]`), along
with `meta_patches(test)`, `make_connected_bm()` and `account(id_, name=,
status=, ownership=, currency=)`. Put the admin tests in
`adops/tests_meta.py` `ConnectViewTests` and the service tests in
`adops/tests.py`.

- `test_connect_loads_the_business_ad_accounts`: the callback creates 2
  accounts with name, currency and health; the message says "2 ad accounts
  added".
- `test_an_inactive_meta_account_is_loaded_disabled`: status 2 → health
  `disabled`, and no relaunch task opens.
- `test_reconnect_updates_without_duplicates`: second connect, same
  accounts → still 2 rows, name updated, health unchanged.
- `test_an_account_owned_elsewhere_stays_there`: shared here, owned by
  another manager → not moved, counted as skipped.
- `test_an_owned_account_moves_here`: owned here, saved under another
  manager → moved.
- `test_loading_failure_keeps_the_token_and_warns`: `list_error` set →
  token still valid, warning shown, no accounts.
- `test_an_expired_token_while_loading_is_marked_invalid`.
- `test_the_new_accounts_are_offered_by_build_on_meta`: after connecting,
  `ad_channels.build.build_options(campaign).accounts` lists them. This is
  the end-to-end check of the bug.

### How to run things (Docker; there is no `.venv` on this machine)

```
docker compose -f docker-compose-dev.yml --profile test run --rm -T test python manage.py test adops ad_channels reviews --noinput
docker compose -f docker-compose-dev.yml --profile test run --rm -T test python manage.py test --noinput          # full suite, about 7 min, 626 tests OK on 2026-12-15
docker compose -f docker-compose-dev.yml --profile test run --rm -T test python manage.py makemessages -l ar --ignore=node_modules --ignore=.venv
docker compose -f docker-compose-dev.yml --profile test run --rm -T test python manage.py compilemessages -l ar --ignore=node_modules --ignore=.venv
```

Every `makemessages` run marks the creatives string *"As the ad states it,
for example "5% down payment…"* fuzzy. Remove its `#, fuzzy` flag before
compiling, or its Arabic disappears.

No schema change is expected, so there's no migration. If one turns out
to be needed, it goes in **its own new migration file**; never edit an
applied one.

## 6. Questions for the owner before building

**Answered 2026-12-15:** 1 (a), new accounts load `healthy` and are usable
at once; 2, inactive accounts load as `disabled`; 3, the demo accounts stay.

1. **New accounts usable at once?** In master's `adops`, a `healthy`
   account is offered straight away by Build on Meta, by "Create campaign"
   and by the spreading rule (FR-6.11). The old branch loaded new accounts
   switched **off** for launch, so an admin turned each one on. `adops`
   has no such switch. Options:
   - (a) Load them `healthy` (usable at once). Recommended: simplest, and
     only real accounts of your connected business get in.
   - (b) Add an "offered for new campaigns" flag to `adops.AdAccount`.
     That needs a migration, and the other selectors must respect it.
2. **Inactive accounts** (Meta status other than 1): load them as
   `disabled` (proposed), or skip them?
3. **The 14 demo accounts** under the unconnected "LeadsHub BM 1–3" come
   from `seed_demo`. Leave them (proposed)? They never appear in Build on
   Meta because their managers have no token.

## 7. State of the branch when this was written

- Branch `feat/meta_campaigns_revisited`, 12 commits on master `82625f9`,
  last commit `4765189`. Not pushed or merged; the owner decides.
- **Uncommitted, waiting for the owner's review:** a fix so Connect with
  Facebook works when the admin is open on a different address from
  `META_LOGIN_REDIRECT_URI` (`adops/admin.py`, `adops/tests_meta.py`, the
  Arabic `.po`/`.mo`). Also the owner's own TODO in `.env.example`; leave
  it as it is.
- In the dev database, the owner has already connected "3erfan Plus"
  (`483043267861493`). After this fix, **Reconnect with Facebook** on it
  loads its accounts; there's no need to connect again from scratch.
- The admin and Facebook Login must be opened on the ngrok address
  (`META_LOGIN_REDIRECT_URI` in `.env`), not on `localhost:8000`: the
  sign-in cookie belongs to one address.

## 8. Project rules that apply

- Read `CLAUDE.md` and `AGENTS.md`. Cite IDs: US-META-01, FR-6.10.
- No cron jobs, background tasks or Sync button for Meta accounts. Loading
  happens only on Connect/Reconnect (the owner's rule, section 4).
- Business logic goes in `services.py`; views and admin stay thin; Meta
  calls go through `ad_channels/meta_ads/`.
- Every user-facing string needs Arabic. Never show or log a token.
- Commits: conventional messages, with no "Co-Authored-By: Claude" line.
  **Don't commit until the owner has reviewed the change.**
