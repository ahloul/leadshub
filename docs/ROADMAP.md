# Roadmap — LeadsHub & Project X

This is the build plan for the requirements in [SRS.md](SRS.md): what to build
next, in what order, what each milestone delivers, and which questions the
business still has to answer.

- **Last updated:** 2026-12-13. M1, M2 and M3 are built; M4 is built except
  edits to Live campaigns and broker media uploads. Q2 (what the daily budget
  caps) was decided on 2026-11-21, and Q30 (the broker sends a request, a
  Media Buyer creates the campaign) on 2026-12-12. Both are built
  (2026-12-12), except the coverage check and estimates. M5 and M7 are built
  (2026-12-12) up to the Meta Graph API call, which the integration adds
  (docs/INTEGRATIONS.md), and the fee on delivery, which waits for Q4.
  M9 is built (2026-12-13) with staff marking accounts by hand (Q24); the
  network's own health check waits for the integration.
  Q31 (a developer is an office like a broker's, plus a view of its own
  projects) was decided on 2026-12-13, and M10 is built on it (2026-12-13).
  **On 2026-12-13 the business answered Q1, Q3 and Q4 and confirmed the
  defaults of Q7 to Q29**, changing two of them (Q16, Q21a) and deciding
  that Google test leads wait in staging. The rules are in SRS §8. M6 can
  start.
- **The SRS decides what the product does. This file decides the order.**
  Where the SRS states a rule, the build follows it as written. Where the SRS
  is silent, this file proposes a default and marks it for the business to
  confirm.
- **Every milestone follows [AGENTS.md](../AGENTS.md):** the permission
  checklist, English and Arabic, light and dark, and tests with every task.

> **OPEN QUESTION: the work waits for one answer.**
>
> - **Q5** Project X tax and fee rates (approving sales in MX)
>
> **Figures still to be supplied** (the rule is decided): the first
> cost-per-lead ranges for the builder's estimates (Q8).
>
> Everything else is decided: Q6 on 2026-11-14, Q2 on 2026-11-21, Q30 on
> 2026-12-12, and Q1, Q3, Q4, Q7 to Q29 and Q31 on 2026-12-13
> ([section 5](#5-questions-for-the-business), SRS §8).

In the milestones, a box that starts with **OPEN QUESTION** means that part of
the work waits for an answer. A box that starts with **DECIDED** records the
business's answer (all former CONFIRM boxes were answered on 2026-12-13).
Search this file for either word to find them all.

## 1. Where the project stands

**Built:**

- Sign-in with lockout after failed attempts, roles and capabilities, custom
  roles and the admin.
- Broker offices as tenants, with memberships.
- English and Arabic with right-to-left layout, and light and dark themes.
- The master catalog: developers, areas, unit types and projects, with each
  project's commission rate.
- Two home pages: `/portal/` and `/back-office/` (the developer's
  `/developer/` was retired by Q31; developers use the portal).
- Sidebar navigation by capability (a drawer on phones), the office team page with email
  invitations, and opening an office with its owner in the admin (M1).
- Brokerage self sign-up with email confirmation and staff approval
  (Q6, decided 2026-11-14).
- The creative library and audience presets (M2).
- The campaign builder, campaign list and campaign page, without the parts
  that waited on Q2 (M3, 2026-11-14). The fee and total beside the budget
  followed on 2026-12-12 (Q2); the coverage check and estimates are next.
- The review queue with its 4-hour SLA, escalation to the lead, briefs and
  the scheduled job runner (M4, 2026-11-14), and "Create campaign", which
  records the campaign a Media Buyer made from a request (Q30, 2026-12-12).

**Not built:** the rest of SRS §3 to §5 (leads, wallet, review queue,
routing, scores, ad accounts, Project X) and the developer
metrics.

**Gaps the first milestones close:**

| Gap | Closed in |
|---|---|
| ~~The page header has no navigation links~~ | M1, done |
| ~~By default a Platform Admin can view broker offices but not create one; today that takes a superuser~~ | M1, done |
| ~~No live view has an event handler yet, so the pattern for guarded actions is not set~~ | M1, done |
| ~~No email settings~~ | M1, done |
| ~~No file storage settings~~ | M2, done |
| ~~No background job runner or scheduler~~ | M4, done |
| The channel layer is in-memory, so a worker process can't push updates to browsers | M5 |
| No production deployment; the Docker setup is for testing only | before real brokers |

## 2. Build order

Sizes are relative (S, M, L), not time estimates.

| # | Milestone | SRS | Needs | Size | Waiting on the business |
|---|---|---|---|---|---|
| M1 | Navigation, office onboarding and team management (**built 2026-11-12**; self sign-up 2026-11-14) | §2.1, §2.2 | — | S | Nothing (Q7, Q28 decided) |
| M2 | Creative library and audience presets (**built 2026-11-12**) | §3.2 | — | M | Nothing (Q29 decided) |
| M3 | Campaign builder | §3.1 | M2 | L | The first cost-per-lead figures (Q8). Q7 to Q11 decided |
| M4 | Review queue, 4-hour SLA and briefs (**built 2026-11-14**, except Live edits and media uploads) | §4.1 | M3 | L | Nothing (Q12, Q13, Q20 decided) |
| M5 | CRM pipeline and organic lead upload (**built 2026-12-12**, except automatic assignment) | §3.3 | — | M | Nothing (Q14, Q15 decided) |
| M6 | Wallet, daily charging and FX | §3.4, §4.4, §8.1 | M3 | L | Nothing (Q1 to Q4, Q9, Q16 to Q19 decided) |
| M7 | Pools, Meta webhook and weighted-draw routing (**built 2026-12-12**; category pools and test-lead staging 2026-12-13; except `MetaClient.fetch_lead` and the per-lead price on delivery) | §4.3, §6.1 | M4, M5, M6 | L | Nothing (Q4, Q10, Q21 decided) |
| M8 | Feedback Score and Spend Tiers | §3.5 | M5, M6 | M | Nothing (Q13, Q22, Q23 decided) |
| M9 | Ad account spreading and relaunch (**built 2026-12-13**, except the network's own health check) | §4.2 | M4, M7 | M | Nothing (Q24 decided) |
| M10 | Developer offices and the projects view (**built 2026-12-13**) | §2.1, §2.2 | M3, M5, M7 | M | Nothing (Q25, Q31 decided) |
| MX | Project X | §5 | file storage from M2 | L | **Open: Q5.** Q26, Q27 decided |

- The order follows a lead's path: asset, campaign, review, lead, charge,
  routing.
- M1 and M2 can start today. M3, M4 and M5 can be built apart from the pieces
  marked open. M6 can start: Q1 to Q4 were answered on 2026-12-13.
- M5 and M6 don't depend on each other.
- MX shares only file storage with the rest. It can run in parallel, or move
  earlier if commissions matter more to the business.

## 3. Decisions already made

These are settled. Don't reopen them in code or in this plan.

| Date | Decision | Basis |
|---|---|---|
| 2026-11-12 | Billing charges actual ad spend, daily. It is not a per-lead price. | §4.4, FR-8.7; project owner |
| 2026-11-12 | The daily budget is a cap, not an average. | §3.1; project owner |
| 2026-11-12 | The media margin and service fee use the §4.4 formulas on actual spend, unchanged: displayed media cost = spend × 1.16, service fee = spend × 0.10. | §4.4, FR-8.7; project owner |

`SRS.md` still describes the charge per lead in §3.4 and §4.3. Q1 and Q4 ask
the business how the two fit together, and `SRS.md` is corrected from the
answers.

## 4. Milestones

### M1. Navigation, office onboarding and team management

SRS §2.1, §2.2. Size S. Start here: it is small, and it is the first page with
event handlers, so it sets the pattern every later milestone repeats (handler
guard, office check, refusal tests).

**Delivers**

- Navigation in the base template for each audience, showing only the links
  the user's capabilities allow. Live pages link with `dj-navigate`.
- Office onboarding: a Platform Admin can create a broker office and its owner
  in the admin. Balances, tier and score stay read-only there.
- A team page at `/portal/team/`, guarded by `access_client_portal` and
  `manage_team`:
  - invite a member by email, with a set-password link built on Django's
    password-reset tokens;
  - deactivate and reactivate a member;
  - grant or revoke `run_campaigns` for a member (the "Conditional" cell in
    §2.2).
- An email backend setting (console output in development).

**Done when**

- An invited member sets a password and lands in the portal.
- A team member, and an owner from another office, are refused by every
  handler (`send_event` tests).
- Granting and revoking take effect on the member's next page load or live
  action (§2.3).

> **DECIDED Q7, Q28 (2026-12-13).** An owner can grant the campaign
> permission only; owners invite and manage team members, not other owners.
> (Q6 is decided: brokerages sign up themselves and staff approve them.)

**Self sign-up (Q6, added 2026-11-14):**

- `/register/` (public, linked from sign-in): company name, the owner's name,
  work email, mobile number and password. It creates a *pending* office and
  signs the person in with no role.
- The person confirms their email from a link (`/register/confirm/…`), and
  the staff who may change offices (`accounts.change_brokeroffice`, Platform
  Admin by default) get an email.
- Until approval, signing in leads to `/register/status/` only: confirm your
  email (with "send the link again"), in review, or turned down.
- In the admin, *Sign-ups to review* (with a count) lists pending offices.
  *Approve* (only once the email is confirmed) makes the applicant the
  Broker Owner; *Reject* keeps the account but shows the decision. Both
  email the applicant in the language they signed up in.
- Offices opened by staff in the admin start active, as before.
- Not built: a limit on how many sign-ups one address can send (the form has
  no rate limit or CAPTCHA yet), and a reason for a rejection.

**Status:** built 2026-11-12, with tests, and checked in headless Chrome on
2026-11-12: phone, tablet and laptop widths, light and dark, English and
Arabic, with no horizontal scrolling. Also checked there: the live actions,
the confirmation before deactivating, accepting an invitation from the
emailed link, and live navigation between pages.

**Known issues (djust 1.2.8, not M1 code).** Found in the browser check;
they need a decision.

1. **A signed-out page doesn't reach the sign-in page.** The WebSocket
   client ignores the server's `navigate` frames; only djust's SSE client
   acts on them.
   - When a session ends while a page is open (sign-out in another tab,
     expiry, or deactivation by an owner), the server refuses the next live
     action and closes the socket.
   - The client then shows "reconnecting" and reconnects about twice a
     second, and each attempt is refused, until the person reloads.
   - Nothing is exposed, but it loads the server.
2. **A reconnect after live navigation shows the first page.** After moving
   from one live page to another (the sidebar links), djust keeps the first
   page's view name in `dj-view`. When the socket reconnects, for example
   after a deploy or when a phone wakes, it mounts that first page's view
   under the new URL until the person reloads.

**Options:**

- Upgrade djust. 1.3.3 is out, but whether it fixes these is unchecked; its
  changelog mentions a `dj-navigate` change (#3749).
- Add a small client script that acts on `navigate` frames. It would wrap
  the browser's WebSocket.
- For issue 2 only, make the sidebar links full page loads.

Where it lives:

- Team rules: `accounts/services.py`. Reads: `accounts/selectors.py`.
- Page: `TeamView` in `leadshub/views.py`, template `leadshub/team.html`.
- Invitation link: `AcceptInvitationView` in `accounts/views.py`. It is
  Django's password-reset confirmation and signs the person in.
- Sidebar links: `leadshub/context_processors.py`.
- Admin: `BrokerOfficeAdmin` asks for the owner on the add form. The user
  list has a "Send a new invitation link" action.

Changes to project-wide rules that came out of M1 (AGENTS.md):

- Pages use Django's `PermissionRequiredMixin`. djust 1.2.8's own mixin takes
  only one permission over HTTP and fails on a list.
- Handler decorators are written `@live.permission_required(...)`.
- `PageLanguageMixin` also runs event handlers in the page language.
- Passwords now go through Django's standard password validators.

### M2. Creative library and audience presets

SRS §3.2, FR-4.2, FR-4.5, FR-5.2 to FR-5.7, FR-5.14. Size M.

**Delivers**

- A `creatives` app. `Creative` carries the FR-5.3 metadata (developer,
  project, area, unit type, language, aspect ratio, offer expiry date), an
  asset type (9:16 reel, carousel, static image, landing page), a publishing
  status, the file and a code such as `CR-2290`.
- Admin screens for Content Managers, with a filter for expired assets
  (FR-5.5) and a sidebar entry. The model permissions go to the Content
  Manager role through a data migration.
- One queryset method that answers "what may a broker use?": published, not
  expired, and matching the project or area (FR-5.7). The library page and
  the builder both call it.
- A read-only library page at `/portal/library/`.
- `AudiencePreset` in `catalog`, with a plain-language name in English and
  Arabic (FR-4.5). The Meta targeting details stay internal. The model has no
  age or gender fields (FR-5.14).
- File storage. Files are served through a view that checks permission,
  because broker uploads and Project X contracts will use the same storage.
  djust 1.2.8 ships an `UploadMixin`; evaluate it before writing upload code.

**Not in this milestone:** broker private uploads (FR-5.8, FR-5.9). They need
the review queue and arrive with M4.

**Done when**

- An expired asset is missing from the library page and the builder queryset,
  tested on both sides of the expiry date.
- An unpublished asset never appears to a broker.
- A file can't be fetched without signing in.
- Only roles with the library permission can manage assets.

> **DECIDED Q29 (2026-12-13).** Everyone in a broker office browses the
> library and opens its files; an offer runs through its end date; a project
> asset takes the project's area and developer.

**Status:** built 2026-11-12, with tests, and checked in headless Chrome:
phone and laptop, light and dark, English and Arabic, filters in the URL,
opening a file, and the admin list.

Where it lives:

- Model, queryset (`Creative.objects.usable()`), admin: `creatives/`.
- Library page: `LibraryView` in `leadshub/views.py`, template
  `leadshub/library.html`.
- Audience presets: `catalog.AudiencePreset`; brokers' list in
  `catalog.selectors.audience_presets()`.
- Private files: `leadshub/files.py`.
- Demo data: `manage.py seed_demo` adds a small catalog, a preset and four
  creatives.

Storage (decided 2026-11-12):

- Uploads use the S3 API: S3 in production, and locally RustFS in Docker
  (`make storage-up`). MinIO no longer publishes its server images.
- Without bucket settings, uploads stay on disk in `media/` (tests, quick
  runs).
- The bucket stays private. The app checks permission and streams every
  file.
- Streaming large videos through the app costs server time. If that matters
  in production, switch to short-lived signed links (`url()` in
  `leadshub/files.py`).
- Not run here: the RustFS service, `make storage-up` and `make docker-up`.
  Docker isn't installed on the machine this was built on.

`UploadMixin`: not needed yet, because staff upload in the admin. Broker
uploads (M4) will use it.

### M3. Campaign builder

SRS §3.1, FR-4.1 to FR-4.7. Size L. Needs M2.

> **Q30 decided 2026-12-12: the builder makes a campaign request**, not the
> campaign itself (section 5, Q30). A Media Buyer creates the real campaign
> in M4. **Built 2026-12-12:** the broker's pages and emails say "campaign
> request" and "Send request" in English and Arabic. The model keeps the name
> `Campaign`: renaming it and its table would change nothing a user sees.

**Delivers**

- A `campaigns` app. `Campaign` belongs to an office and has a code such as
  `LH-C-0051`. The six §3.1 states are an explicit state machine: each
  transition is a model method and anything else is refused.
- The five-step wizard at `/portal/campaigns/new/`. The step is in the URL
  and the draft is saved to the database at every step. djust ships a
  `WizardMixin`; check whether it supports database drafts before building
  one.
  1. Target: one project, or a category across an area (FR-4.1).
  2. Destination: the platform dark page or the broker's connected page
     (FR-4.3, FR-4.4).
  3. Creative, from the M2 queryset (FR-4.2).
  4. Audience preset (FR-4.5).
  5. Budget (daily or lifetime), dates, and the CPL and daily-lead estimates
     (FR-4.6, FR-4.7).
- "Run" checks wallet coverage and moves the campaign from Draft to AI
  Building.
- A campaign list and a detail page. The list follows the product
  prototype: search (project, developer, area, unit type or code) and
  filters for status, channel, goal, developer and project, all in the URL;
  a table on laptops and cards on smaller screens; Edit (a draft, at its
  first missing step), Fix (Needs Changes) or Open on each row. Its Leads,
  Interested, No answer and CPL columns show "—" until leads arrive (M5,
  M7). A campaign can be edited while it is Draft or Needs Changes.
- Guards: the list and detail pages need `access_client_portal`. The builder
  and every action also need `run_campaigns`. Every handler checks that the
  campaign belongs to the user's office.

**Done when**

- Every allowed state change works and every other one is refused.
- Another office's campaign is refused by every handler.
- An expired or unpublished creative can't be chosen, also when the request
  is forged.
- No page or form mentions age or gender.

> **Q2 decided 2026-11-21: the daily budget caps the media cost the broker
> sees** (section 5, Q2). **Built 2026-12-12:** the budget step, the summary
> and the request page show the service fee and the most charged ("$30.00
> media cost, $2.59 service fee, $32.59 a day"), from `campaigns/pricing.py`.
> The broker never sees the actual ad spend. Not built yet: the coverage
> check and the estimates.

> **DECIDED Q7 to Q11 (2026-12-13).** Team members without the campaign
> permission can view campaigns but not change them; estimates come from a
> benchmark table that staff keep (the business still has to supply the
> first figures); coverage follows the rule in Q9, with one day needed to
> submit; a dark-page campaign has one creative; a connected page is a typed
> handle that staff verify.

**Status:** built 2026-11-14 without the parts that wait on Q2, with tests,
and checked in headless Chrome over the live WebSocket: every step, Run,
the locked builder after Run, phone and tablet widths, Arabic and dark mode.
Reworked the same day to follow the product prototype
(leadshub.creatures.click, "Build a campaign") in the app's own colours.

Where it lives:

- `campaigns/`: the `Campaign` model and its state machine (`TRANSITIONS`,
  one method per change), the rules in `services.py` (each takes the person
  acting; another office's campaign raises `PermissionDenied`), reads in
  `selectors.py`, the step forms, the live views and their templates.
- The builder, in the prototype's order: type (specific or general), target
  (developer and project, or any two of area, developer and unit type; the
  channel, Meta or Google; and where the ads appear: platform dark page,
  platform landing page, or the office's own account; and the "get more
  leads" options), creative, audience (with the optimization goal), budget
  and run. Each step is its own live view at `/portal/campaigns/<id>/<step>/`
  (`/portal/campaigns/new/` for the first), so the step is in the URL and
  each save stores the draft. A summary of the choices sits beside it.
- `/portal/campaigns/` (list, `?status=&page=`) and
  `/portal/campaigns/<id>/` (Run, Discard draft).
- `/portal/pages/`: the office's own Instagram accounts, Facebook pages and
  Google Ads accounts (FR-4.4), guarded by the new
  `manage_connected_accounts` capability (Broker Owner; data migration
  `campaigns.0003` grants it to existing databases). Staff who manage ad
  accounts (Platform Admin, Media Buying Lead) verify them in the admin.
- The Meta and Google integration plugs in at `campaigns/integrations/`
  (docs/INTEGRATIONS.md). Until then every channel uses a manual client that
  makes no calls.
- Creatives a campaign may use: `creatives.selectors.for_campaign()`. A
  specific campaign takes the project's assets and its area's area-wide
  ones; a general campaign takes every asset matching its area, developer
  and unit type.
- Demo data: `seed_demo` adds the office's Instagram account, a half-built
  draft and one in AI Building.

Not built yet:

- The wallet coverage check on Run, the cost-per-lead and lead estimates
  (FR-4.7) and the prototype's "AI suggestion" beside the budget. They waited
  on Q2, decided 2026-11-21, and are next: the most an office can be charged
  a day is `Campaign.budget_breakdown.total`. The place for the check is
  marked in `campaigns.services.run_campaign`.
- Any call to Meta or Google, and signing in with them (docs/INTEGRATIONS.md).
- Moving a campaign to Paused (Low Balance) or Ended on a schedule: the
  model methods exist and are tested; wallet jobs (M6) and a schedule-end
  job will call them. Staff pausing, resuming and ending one is built (see
  "Staff pause, resume and end" below).
- The prototype's "this creative is already live in another campaign" tip:
  it needs pools (M7).

Choices made while building (no SRS rule):

- Budgets are in US dollars, like the pools' combined budget (§6.2).
- A general campaign needs at least two of area, developer and unit type,
  as the prototype says. The SRS example (FR-4.1) is area plus unit type.
- The dark page runs on Meta only; Google campaigns use the platform landing
  page or the office's Google Ads account.
- Accounts added by hand can be used before staff verify them; the campaign
  page says so, and review checks them (Q11).
- djust's `WizardMixin` isn't used: it keeps answers in the live view
  rather than in a saved draft, and doesn't put the step in the URL.
- Creatives are picked with one click per card, saved at once: djust's
  form submit sends only one value per field name, so checkboxes can't
  carry several.
- Only a Draft can be discarded. A campaign that was sent to review is kept.

### M4. Review queue, 4-hour SLA and briefs

SRS §4.1, FR-6.1, FR-6.2, FR-6.7, FR-7.6. Size L. Needs M3.

> **Q30 decided 2026-12-12: the Media Buyer creates the campaign** as its own
> internal record, linked to the broker's request (section 5, Q30). **Built
> 2026-12-12:** "Create campaign" on the task page saves a `PlatformCampaign`
> (routing ID, Meta campaign ID, ad account, ad spend cap, who and when) and
> the request goes Live. Migrations 0004 and 0005 moved the IDs "Mark
> deployed" kept on the request onto it. Platform Admin, Media Buyers (and so
> leads) and Finance Managers see them in the admin, read only.

**Delivers**

- `ReviewTask`, with a code such as `TSK-5521`, for campaign creations,
  campaign edits and media uploads (FR-6.1). Each task is due four hours
  after it is created, around the clock (FR-6.7).
- The queue at `/back-office/queue/`: open tasks ordered by deadline with
  live countdowns, filters (mine, unassigned, near breach), the open count
  and the median decision time.
- Assigning needs `assign_campaign_tasks`. Approving and rejecting need
  `review_campaign_tasks`.
- Rejecting moves the campaign to Needs Changes and shows the reasons to the
  broker. Sending it again opens a new task.
- Approving writes a brief, `BRIEF-TSK-5521`, in the structure of the §4.1
  example. A brief is never changed after it is written.
- "Create campaign" (Q30): the media buyer records the campaign made on the
  network, with the Meta `adset_id` and the ad account. The request becomes
  Live, and the ad set mapping that M7 routes by is created. A minimal list of Business Managers and ad accounts arrives
  here; M9 adds the health and relaunch flow.
- Edits to a Live campaign and broker private uploads (FR-5.8, FR-5.9) enter
  the same queue.
- The first scheduled job: tasks near breach escalate to the people who can
  assign tasks (`assign_campaign_tasks`), which is the Media Buying Lead by
  default. This milestone adds the job runner and scheduler (section 6).

**Done when**

- Countdown, breach and escalation are tested with a controlled clock.
- A generated brief has every key of the §4.1 example.
- Reject reasons are visible to the campaign's office and to no other.
- Each action refuses a role without its capability.

> **Q2 decided 2026-11-21.** The brief hands the media buyer the platform
> cap, the broker's budget ÷ 1.16 ($25.86 for $30), not the broker's figure.
> The task page shows both. Built 2026-12-12.

> **DECIDED Q12, Q13, Q20 (2026-12-13).** A campaign becomes Live when the
> buyer records the ad set ID; media uploads are decided by the people who
> manage the creative library; escalation happens when one hour is left;
> notices go out in the app and by email.

**Built (2026-11-14), in `reviews/`:**

- `ReviewTask` (`TSK-0001`) opens on Run, due four hours later. A task sent
  again after changes is "Campaign sent again" and links the earlier
  reviews. Campaigns already in AI Building got a task in a data migration.
- `/back-office/queue/`: open tasks with live countdowns (Silver and higher
  first, then by deadline), filters (mine, unassigned, near breach), the
  open, near-breach and past-limit counts, the median decision time and the
  share within 4 hours over 30 days, and approved campaigns waiting for
  launch. It refreshes every 15 seconds.
- `/back-office/queue/<id>/`: the campaign with the internal targeting and
  creatives; assign (the lead), take, approve, or send back with reasons;
  then the brief (copy or download as JSON) and "Create campaign".
- Who decides (a default, kept when Q13 was decided on 2026-12-13): a buyer decides tasks
  assigned to them or to nobody (deciding takes it); a buyer can take an
  unassigned task; whoever can assign tasks can decide any.
- Rejecting emails the office's people who can run campaigns, in the
  office's language. The SLA escalation emails everyone who can assign
  tasks, once per task, from a django-q2 schedule (every minute).
- Media buyers can open creative files (they check them and hand them to the
  agent).

**Not built yet:**

- Edits to a Live campaign and broker private uploads (FR-5.8, FR-5.9) in
  the queue: neither exists yet. The task `Kind` has room for both.
- In-app notices (Q20): email only for now.
- The list of Business Managers and ad accounts: "Create campaign" takes the
  ad account as text and stores it in `PlatformCampaign.ad_account_id` (M9
  adds the list). The ad set mapping M7 routes by is
  `PlatformCampaign.external_id`.

**Staff pause, resume and end** (owner, 2026-12-16; no SRS ID yet). Built
2026-12-16, with tests (`campaigns/tests_switch.py`):

- Platform Admin and the Media Buying Lead (new capability
  `manage_live_campaigns`, granted by `accounts/migrations/0013`) pause,
  resume or end a campaign from "Campaigns on the networks" in the admin:
  buttons on its page (each asks first) or list actions.
- `campaigns.services.switch_delivery` calls Meta first (PAUSED, ACTIVE,
  ARCHIVED through `MetaClient`), then moves the request: Live → Paused
  (a new state, not in SRS §3.1), Paused → Live, Live or Paused → Ended.
  If Meta refuses, the status stays and Meta's reason is shown.
- Refused without calling Meta: a campaign LeadsHub didn't build on Meta
  (`AdPlatformClient.can_switch`), a pool member, a halted campaign.
- A paused campaign still routes late leads and counts on its ad account.
  A wallet top-up (M6) never resumes what staff paused.
- Pools (owner, 2026-12-16: "pausing/stop/resume a pool should pause
  every campaign underneath it"): "Pools" in the admin has the same three
  actions (`switch_pool`, same capability). Meta switches the pool's ad
  set's campaign, then the pool moves (Paused takes no new members,
  Terminated none) and every member request in the move's sources moves;
  the others (e.g. Paused low balance) keep their status. A pool whose ad
  set was entered by hand is refused. The old pool actions that only
  changed the pool's status are gone (`set_pool_status` stays as the rule).
- Open: what the broker may do (FR-4.10, Paused by client).

### M5. CRM pipeline and organic lead upload

SRS §3.3, FR-9.1, FR-7.11. Size M. Needs nothing, so it can be built alongside
M3 and M4.

> **Built 2026-12-12** in the `leads` app (named for what it holds; the
> pipeline is its broker side): `/portal/leads/` and `/portal/leads/<id>/`,
> the history (`LeadEvent`), and CSV batches at `/back-office/leads/upload/`.
> New capabilities: `assign_leads` (Broker Owner, Q14) and
> `upload_lead_batches` (Platform Admin, Media Buyer; Q15), granted to
> existing roles by `leads/migrations/0002_lead_permissions.py`. Not built:
> the office's automatic assignment in turn (Q14).

**Delivers**

- A `crm` app. `Lead` follows §6.2, with a code such as `LD-48213` and the
  six pipeline stages. The two money fields from §6.2 are added but stay
  empty until Q4 is answered.
- A history of every status change and note, with who and when. The Feedback
  Score (M8) is computed from it, so it must exist from the first lead.
- The pipeline at `/portal/leads/`, guarded by `work_leads`: filters in the
  URL, a lead page, status changes and notes. Phone numbers render
  left-to-right.
- No duplicate suppression (FR-7.11): no uniqueness rule on phone or name.
- CSV upload of organic lead batches for Media Buyers in the back office.
- A lead that arrives appears on open pipeline pages without a reload. In
  production this needs the Redis channel layer (section 6).

**Done when**

- A member can't open or change another office's lead through any handler.
  Under the Q14 default, a member also can't open a colleague's lead.
- Every status change and note lands in the history with the user and time.
- The same person uploaded twice gives two leads.
- A CSV with a broken row is reported, and the batch is not half-saved.

> **DECIDED Q14, Q15 (2026-12-13).** Leads are assigned to a person, the
> owner sees all of them and a member sees only their own; the media buyer
> picks the campaign or pool for an organic batch.

### M6. Wallet, daily charging and FX

SRS §3.4, §4.4, FR-8.1 to FR-8.5, FR-8.7, FR-8.11 to FR-8.14, FR-6.13,
FR-9.14. Size L. Needs M3.

**Delivers**

- A `wallet` app with a ledger that is only ever added to. The balances on
  `BrokerOffice` become a running total, updated in the same transaction as
  each entry.
- Top-ups, kept in the currency paid (FR-8.1). Manual credits by Finance come
  first (FR-8.4). Fawry pay codes with the EGP 20,000 minimum (FR-8.2) and
  cards (FR-8.3) sit behind one gateway interface and are switched on when
  the merchant accounts exist.
- A daily USD/EGP rate table that Finance keeps (`manage_fx_and_pricing`).
- Actual ad spend per ad set per day, stored internally. Staff enter it at
  first; reading it from Meta can follow.
- The daily charge (section 3): each day's actual spend is charged as
  displayed media cost (spend × 1.16) and service fee (spend × 0.10), per
  FR-8.7.
- The wallet page at `/portal/wallet/`, guarded by `manage_wallet`: balances,
  a statement with displayed media cost and service fee, days of coverage
  and the low-balance warning (FR-8.11).
- Jobs: warn below three days of coverage, pause campaigns below the 24-hour
  minimum (FR-6.13), and resume them after a top-up.
- An internal finance page, guarded by `view_internal_financials`, with
  actual spend and the margin kept.
- Price overrides (Q4, SRS §8.1): Finance sets a fixed USD price per lead
  for a campaign, or for an organic batch. Such a campaign is charged that
  price for each lead on delivery, at the sign-up-day rate, instead of its
  ad spend. Each override records the operator, time, old price, new price
  and reason (FR-8.12, FR-8.14).
- Pools: a pool's daily charge is divided by budget share (Q3).
- Spend above a cap is carried to later days of the same week (Q16).

**Done when**

- The charges for a week add up to that week's actual spend × 1.26, apart
  from what is still above the caps at the end of the week, which the
  platform bears (Q16). Campaigns with a price override are charged per lead
  instead.
- Each balance always equals the sum of its ledger entries, also when a
  top-up and a charge happen at the same moment.
- A ledger entry can't be edited or deleted, in the admin or in code.
- No portal page or response contains actual spend, the margin or an ad
  account identifier. A test scans every portal page for them (FR-9.14).
- Every action refuses a role without its capability.

> **DECIDED Q1, Q3, Q4 (2026-12-13).** Build from the SRS copy and these
> answers (SRS §8.1). A pool's daily spend is divided by budget share.
> Nothing is charged when a lead arrives, except under a price override; the
> USD price and rate stored on a lead are that day's charge ÷ that day's
> leads, for information. Organic leads are free unless Finance sets a price.
> What the budget caps (Q2) was decided on 2026-11-21.

> **DECIDED Q9, Q16 to Q19 (2026-12-13).** Coverage follows the rule in Q9
> (one day to submit); spend above a cap is carried to later days of the
> same week (changed from the default); EGP is spent before USD, and the
> office can switch; the rate is the Central Bank of Egypt's USD sell rate,
> entered daily by Finance, and a day's charge waits for it; a refund is a
> wallet credit or a recorded withdrawal.

### M7. Pools, Meta webhook and weighted-draw routing

SRS §4.3, §6.1, FR-7.1 to FR-7.3, FR-7.6, FR-7.8, FR-7.9, FR-7.11, FR-7.12.
Size L. Needs M4, M5 and M6.

> **Q30 decided 2026-12-12.** Routing finds a lead's campaign by the ad set
> id on the campaign record the Media Buyer created, not on the broker's
> request.

> **Built 2026-12-12**, ready for the Meta and Google integration
> (docs/INTEGRATIONS.md): `CampaignPool` (opened or joined from "Create
> campaign"; paused or ended in the admin), both webhooks with their
> secrets, the stored `InboundLead`, the background routing with the
> weighted draw and `RoutingDrawLog`, staging ("Leads waiting" in the
> admin, released when the campaign is recorded), the delivery time, the
> Graph API stand-in and `manage.py replay_sample_leads`. Left: the real
> `MetaClient.fetch_lead`, and the fee on delivery (Q4). A draw weighs each
> member by the broker's budget a day (`Campaign.daily_budget_usd`), not
> the ad spend cap. When no member of a pool is Live, its leads go to all
> members by the same draw, so a lead is never dropped.

**Delivers**

- `CampaignPool`, with a code such as `PL-0042`: dark-page campaigns with the
  same creative, project and audience share one pool and one Meta ad set
  (FR-7.1, FR-7.3). Connected-page campaigns are never pooled (FR-7.2).
- The webhook at `POST /api/v1/webhooks/meta/leadgen` (§6.1). It checks
  Meta's signature, stores the raw event first and ignores a repeated
  `leadgen_id`.
- A worker that follows the §4.3 sequence: fetch the lead from the Graph
  API, map its `adset_id`, run the weighted draw (P = B_i / B_total, FR-7.8),
  insert the lead into the winner's CRM and write the draw log, in one
  transaction.
- `RoutingDrawLog` keeps the seed, the weights, the winner and the time, and
  is never changed (FR-7.9). Any draw can be replayed from its row.
- Leads from an unmapped ad set wait in a staging queue in the back office
  and are released when an admin maps the ad set. They are never dropped
  (FR-7.6).
- The time from Meta's first ping to delivery is stored for every lead and
  checked against the 60-second target (FR-7.12).
- A stand-in for the Graph API and a command that replays sample webhooks,
  so the whole chain runs in tests and demos without Meta.

**Done when**

- Over many seeded draws, each broker's share of leads matches its budget
  share.
- Changing an office's score or tier does not change its odds (FR-11.11).
- The same person registering twice gives two leads and two draws (FR-7.11).
- A webhook with a bad signature is refused, and a repeated one creates
  nothing.
- An unmapped lead survives a restart and is delivered after mapping.

> **DECIDED Q4 (2026-12-13).** Step 4 of the §4.3 sequence ("deduct the
> fee") charges nothing for an ordinary campaign: it pays its daily spend
> (M6). A campaign or organic batch with a Finance price override is charged
> that price per lead on delivery (built with M6).

> **DECIDED Q10, Q21 (2026-12-13).** A dark-page campaign has one creative;
> **category campaigns on the dark page pool when they share area, unit
> type, audience and creative** (changed from the default). Built
> 2026-12-13: a pool holds a project or a general target (area, developer
> and unit type, each possibly "any"), and only the same target matches
> (`campaigns.selectors.pool_key`). A lifetime budget enters the draw as
> budget ÷ scheduled days; a brief for a connected page names no pool.

> **DECIDED (2026-12-13): Google test leads wait in staging.** A lead that
> Google marks as test data (`is_test`, from "Send test data") stops in
> "Leads waiting" with the status "Test lead, not routed" and is never
> routed to a broker. Built 2026-12-13 (`leads.services`, docs/INTEGRATION_GUIDE.md).

### M8. Feedback Score and Spend Tiers

SRS §3.5, FR-11.2, FR-11.3, FR-11.7, FR-11.11. Size M. Needs M5 and M6.

**Delivers**

- The score, from the M5 history: Coverage 30%, Speed 25%, Depth 25%,
  Completeness 20% (FR-11.2). Not Interested counts the same as Serious
  (FR-11.3).
- Tiers from 90-day spend and the score gate of 70 (FR-11.7), recalculated
  every night.
- The tier benefits: Silver tasks get priority in the review queue (M4), and
  Gold pays an 8% service fee in the daily charge (M6). Platinum is recorded
  only; its benefits are out of scope (section 7).
- A portal page with the score by dimension and the progress to the next
  tier.

**Done when**

- Two offices that differ only in Serious versus Not Interested get the same
  score.
- A tier changes on the right side of each spend boundary and of score 70.
- The M7 routing tests still pass: score and tier never reach the draw.

> **DECIDED Q13, Q22, Q23 (2026-12-13).** Silver tasks are listed first;
> the Speed scale runs from one hour to 72 hours; the score covers the last
> 90 days and Closed Won counts as depth; spend means what the wallet was
> charged; tiers are recalculated nightly and apply from the next day; an
> office scoring under 70 is Bronze.

### M9. Ad account spreading and relaunch

SRS §4.2, FR-6.10 to FR-6.12. Size M. Needs M4 and M7.

**Delivers**

- Business Managers and ad accounts (codes such as `ACC-03`) with a health
  status, managed in the admin under `manage_master_data`.
- A spreading rule that places each new ad set on a healthy account, and a
  warning when fewer than 14 accounts or 3 Business Managers are active
  (FR-6.11).
- When an account is disabled: its campaigns are flagged, their ad set
  mappings are halted so their leads go to staging, and relaunch tasks open
  with new briefs for a healthy account (FR-6.12).

**Done when**

- Disabling an account flags exactly its campaigns and no others.
- A lead that arrives for a halted mapping is staged, not lost.
- No portal page shows an account code or its health (§2.2, FR-9.14).

> **DECIDED Q24 (2026-12-13).** Staff mark an account disabled by hand at
> first; the broker sees no change of state during a relaunch.

**Status:** built 2026-12-13, with tests (`adops/tests.py`).

- The `adops` app: `BusinessManager`, `AdAccount` (code `ACC-03` from its
  id, health healthy or disabled) and `HealthChange`, a history that is
  never changed. In the admin under "Ad accounts": buyers see them; Platform
  Admin and the Media Buying Lead add and edit them, and mark one disabled or
  healthy again (a confirmation page asks for the reason). Existing roles get
  these permissions from `adops/migrations/0002_ad_account_permissions.py`.
- `PlatformCampaign` and `CampaignPool` link to an `AdAccount` instead of a
  typed ID. Migrations `campaigns` 0008 to 0010 copy the typed IDs into
  accounts (healthy, without a Business Manager: staff add it).
- Spreading (FR-6.11): "Create campaign" lists the healthy accounts of the
  channel, least loaded first (running ad sets; a pool counts once; then the
  Business Manager's load), and preselects the first. The queue and the
  admin warn below 14 healthy Meta accounts or 3 Business Managers.
- Disabling (FR-6.12, `adops.services.disable_account`): in one
  transaction the running campaigns and pools on the account are halted
  (`halted_at`); their leads wait in staging; one relaunch task per ad set
  opens in the review queue, due in four hours, with its brief written at
  once (a `relaunch` block: the disabled account, the suggested one, the
  routing key replaced, a pool's members). Ended campaigns are left alone.
- Relaunching: the buyer records the new ad set and a healthy account on the
  task ("Record relaunch"). A `Relaunch` row keeps the old IDs, so leads that
  waited, and any still sent to the old ad set, go to the relaunched
  campaign. A pool moves as one.
- Defaults used here, for the business to confirm with Q24: leads that
  waited during a relaunch go to the relaunched campaign; a pool relaunches
  as one task; marking an account healthy again doesn't undo relaunches
  already open.
- For the integration: `AdPlatformClient.account_health(account)` (a
  schedule asks it every 15 minutes; it returns None until written) and
  `launch(campaign, *, ad_account)` (docs/INTEGRATIONS.md).

### M10. Developer offices and the projects view

SRS §2.1, §2.2 (changed by Q31, decided 2026-12-13). Size M. Needs M3, M5
and M7.

**Status:** built 2026-12-13, with tests (`leadshub/tests.py`
`ProjectsPageTests`, `DeveloperOfficeTests`; `accounts/tests.py`). The
figures are in `leadshub/figures.py`; the pages are `ProjectsView` and
`ProjectFiguresView` (`/back-office/projects/`). Not yet checked in a
browser.

**Delivers**

- A developer is a client-portal office (Q31): `BrokerOffice` gets an
  optional link to its `catalog.Developer`, set by staff in the admin (one
  office per developer). Its people use every broker page as they are.
- A client role "Developer" with `view_project_metrics`, held by the owner
  of a developer office besides Broker Owner.
- The projects view at `/portal/projects/`, guarded by
  `access_client_portal` and `view_project_metrics`, and only for an office
  linked to a developer: for each of its projects, the number of active
  brokers, live campaigns and leads by channel, over the last 30 days.
- The same figures for internal roles in the back office.
- The read-only developer audience is retired: `access_developer_view`, the
  "Developer Read-Only View" role, `User.developer` and `/developer/`, with
  a migration.

**Done when**

- A developer office can do everything a broker office can, and runs
  campaigns on any project.
- It sees figures for its own developer's projects only; a broker office,
  or a developer office looking at another developer's project, gets
  nothing.
- No response contains a broker's name, a campaign's settings or a
  customer's details. A test scans the page for them.
- The role matrix and page-access tests have no developer audience left.

> **DECIDED Q25, Q31 (2026-12-13).** "Channel" is how the lead came in;
> figures cover the last 30 days; fewer than three brokers shows as "fewer
> than 3"; staff link the office to its developer; the owner holds the
> Developer role besides Broker Owner; existing read-only developer accounts
> lose access.

### MX. Project X

SRS §5. Size L. Needs only the file storage from M2, so it can be built in
parallel or moved earlier.

**Delivers**

- A `projectx` app. A broker registers a sale: developer and project from
  the catalog, the gross sale value and the proof of sale (§5.1 step 1).
- Staff validate the documents. A valid sale takes the project's commission
  rate, copied onto the sale so later rate changes don't alter it (step 2).
- The §5.2 calculation: gross commission, withholding taxes, bank collection
  fees and net payout (step 3). The rates are dated settings in the admin
  and are copied onto each sale.
- Approval starts a 30-day countdown that the broker sees in the portal. At
  maturity a check collection voucher is generated (step 4).
- New capabilities, because none of the existing 14 covers registering or
  validating a sale, and a new row in the §2.2 matrix.

**Done when**

- The figures on a sale match the §5.2 formulas, and they don't move when
  the project's rate or the tax settings change later.
- A sale can't be approved while the rates are missing.
- A broker can't open another office's sale or its documents.

> **OPEN QUESTION Q5: Project X tax and fee rates.** Registration and
> validation can be built first. Approving a sale waits for the rates.

> **DECIDED Q26, Q27 (2026-12-13).** The Broker Owner registers a sale;
> Platform Admin and Finance Manager validate it; the voucher is a plain
> printable page in Arabic and English.

## 5. Questions for the business

Each question gives what the SRS says, what was unclear, and the answer.
When an answer arrives, write it into [SRS.md](SRS.md) in a section marked
"added during build" (§2.3, §8), update the milestone, and mark the question
decided here.

### 5.1 Open questions: the work waits for these

#### Q5. Project X tax and fee rates

> **OPEN QUESTION. Blocks approving sales in MX.**

- **The SRS says:** net payout = gross commission − (withholding taxes + bank
  collection fees) (§5.2). It gives no rates.
- **Ask** (best answered by the accountant): the withholding tax rate or
  rates; the bank collection fee, and whether it is a percentage or a fixed
  amount; and whether any other deduction applies.
- **No default.** The rates will be dated settings in the admin, and no sale
  can be approved until they are entered.

### 5.2 Decided questions

On 2026-12-13 the business answered Q1, Q3 and Q4 and confirmed every
default from Q7 to Q29, except Q16 and Q21(a), which it changed (marked
**Changed** below). The rules are written into SRS §8.

#### Q2. What the daily budget caps (M3, M4, M6) — decided 2026-11-21

- **The SRS says:** the broker sets a daily or lifetime budget (§3.1 step 5).
  The wallet is charged actual spend × 1.26 (§4.4). The example brief hands
  the broker's own figure, $30 a day, to the media buyer (§4.1).
- **Decided:** the budget caps the media cost the broker sees (option 2 of
  three put to the business). In the business's words: the customer sees the
  $30 plus the service fee; the media cost is secret. For a $30 daily budget:
  - the broker sees a media cost of up to $30 and a service fee of up to
    $2.59, so up to $32.59 is charged that day;
  - Meta or Google get up to $25.86 (the budget ÷ 1.16). This actual ad
    spend, and the margin, stay internal (§2.2, FR-9.14). Brokers and
    developers never see them.
- **Not chosen:** a cap on ad spend (Meta gets $30, the broker pays up to
  $37.80) or a cap on the total charged (Meta gets $23.81, the broker pays up
  to $30).
- **What follows:**
  - the brief hands the media buyer the platform cap, $25.86, not $30 (M4);
  - the budget step shows the fee and the total beside the budget (M3);
  - the most an office can be charged in a day is the budget × 1.26 ÷ 1.16
    (Q9, M6).
- **Assumed, to confirm:** a total (lifetime) budget caps the media cost the
  same way.
- **Changed 2026-12-15 (owner):** on Meta, the platform cap is the media
  buyer's **starting value, not a limit**. "The broker shouldn't limit
  anything in the buyer view": Build on Meta (`ad_channels.build`) lets the
  buyer set any budget and dates Meta accepts, above the cap and outside the
  broker's dates. Only Meta's own rules still apply: at least 1 USD, a last
  day after today, the start on or before the last day, a last day for a
  total budget. **Open for M6:** who pays spend above the broker's budget
  (the broker, or the platform as in Q16).
- **No requirement ID:** the SRS copy doesn't state this. Code and tests cite
  ROADMAP Q2 until Q1 brings the original text.

#### Q30. Who creates the campaign (M3, M4) — decided 2026-12-12

- **Decided:** the broker sends a **campaign request**. The real **campaign**
  is created by a Media Buyer.
- **The request** (the broker's builder, M3) holds the type, target,
  creative, audience and budget. The broker sees only the request and its
  status.
- **The campaign** (M4) is a separate, internal record linked to its
  request. The Media Buyer creates it from the approved brief. It holds:
  - the platform cap (the budget ÷ 1.16, Q2);
  - the ad account;
  - the platform's campaign and ad set ids;
  - who created it and when.

  Only internal staff see it. Brokers and developers never see its ad spend
  or ad account details.
- **Assumed, to confirm:**
  - one campaign per request;
  - "Mark deployed" becomes "Create campaign";
  - the request goes Live when its campaign is created.

#### Q31. What a developer can do (M10) — decided 2026-12-13

- **Decided:** a developer works like a broker. It has an office in the
  client portal and runs campaigns, works its leads, keeps a wallet and a
  team, the same as any broker office. It has **one extra feature**: a view
  of its own projects (from the catalog).
- **Campaigns:** any project, like a broker: its own projects, other
  developers' projects and category campaigns. It pays the same fees.
- **The read-only Developer View is replaced.** The separate developer
  audience (`access_developer_view`, `/developer/`, the "Developer Read-Only
  View" role) is retired; developers are client-portal offices linked to
  their developer in the catalog.
- **The projects view shows totals only** (Q25): active brokers, live
  campaigns and leads by channel on its projects, with no broker names;
  fewer than three brokers shows as "fewer than 3".
- **This changes SRS §2.1 and §2.2**, where the developer is a read-only
  role in its own audience. The SRS matrix was updated when M10 was built.
- **Assumed, to confirm:**
  - staff link an office to its developer in the admin (one office per
    developer); developers don't pick it themselves at sign-up;
  - the projects view is a capability (`view_project_metrics`) given by a
    client role "Developer" that the owner of a developer office holds
    besides Broker Owner, so the owner can be given it or not like any role;
  - existing Developer Read-Only View accounts lose their access when the
    audience is retired (none are expected in production; checked before
    the migration runs).

#### Q1. The full original SRS (M6) — decided 2026-12-13

- **Asked:** the complete original SRS, or its finance section (§8),
  because the copy has gaps (FR-8.6, FR-8.8 to FR-8.10) and doesn't state
  that billing charges actual spend daily.
- **Decided:** no fuller version is needed. Build from `SRS.md` and the
  answers recorded in SRS §8 (added during build), which code and tests
  cite.

#### Q3. How a pool's daily spend is divided between its brokers (M6) — decided 2026-12-13

- **Decided: by budget share.** Each broker pays the same share of the
  pool's day's spend as their share of the pool's daily budget (38.89%,
  33.33% and 27.78% in the §4.3 example), whatever number of leads the draw
  gave them that day. This keeps each daily budget a cap (Q2).
- **Not chosen:** dividing the spend by the leads each broker received, or a
  weekly adjustment by leads.

#### Q4. What the per-lead amounts mean when charging is daily (M6, M7) — decided 2026-12-13

- **(1) A charge on delivery:** none for an ordinary campaign. It pays its
  daily spend charge (FR-8.7, Q2) and nothing per lead.
- **(2) The USD price and rate stored on a lead (§6.2):** for information
  only: the broker's charge for that day ÷ the leads they received that day,
  with that day's rate.
- **(3) A price override (FR-8.12, FR-9.7):** Finance sets a fixed USD
  price per lead for a campaign. That campaign is then charged the price for
  each lead on delivery, converted at the sign-up-day rate (§3.4 steps 2 to
  4), **instead of** its ad spend.
- **(4) Organic leads:** free, unless Finance sets a price per lead for the
  batch (the "organic imports" override).

#### Q6. How a new brokerage gets its account (M1) — decided 2026-11-14

- **The SRS says:** nothing about sign-up.
- **Decided:** both. Staff can still open an office in the admin, and a
  brokerage can sign up itself; it confirms its email and a Platform Admin
  approves it before the portal opens (see M1, "Self sign-up").

#### Q7. What an owner can let a team member do (M1, M3) — decided 2026-12-13

- **The SRS says:** a team member can't change campaign budgets or top up the
  wallet "unless the Broker Owner grants explicit permission" (§2.1). The
  §2.2 matrix marks campaigns as "Conditional" for the team, but wallet
  top-up as not allowed.
- **Default:** the owner can grant the campaign permission only, as in the
  matrix. Team members without it can see the office's campaigns but not
  change them.
- **Alternative:** the owner can also grant wallet top-up, as §2.1 reads.
- **Decided 2026-12-13:** the default.

#### Q8. Where the cost-per-lead and lead estimates come from (M3) — decided 2026-12-13

- **The SRS says:** the builder shows "live CPL and daily lead estimates"
  (FR-4.6, FR-4.7). It names no source.
- **Default:** a table that staff keep in the admin, with a low and a high
  cost per lead for each project, falling back to area and unit type, then
  area. The builder shows a range and calls it an estimate. Later the
  figures can come from the platform's own history.
- **Needed from the business:** the first set of numbers.
- **Decided 2026-12-13:** the default. **Still needed:** the first set of
  numbers.

#### Q9. The wallet coverage rule (M3, M6) — decided 2026-12-13

- **The SRS says:** the builder checks coverage before submission (§3.1).
  Campaigns pause when the wallet is "below the 24-hour minimum threshold"
  (§3.1) and "at zero coverage" (FR-6.13). A warning fires below three days
  (FR-8.11). It gives no formula, and nothing on how EGP and USD balances
  combine.
- **Default:**
  - Days of coverage = wallet value ÷ the most the office can be charged in
    a day.
  - Wallet value = USD balance + EGP balance at the latest rate. This is for
    the estimate only; no money is converted.
  - The most the office can be charged in a day comes from the daily budgets
    of its Live and AI Building campaigns: under Q2, each daily budget ×
    1.26 ÷ 1.16 (the media cost plus the service fee, $32.59 for $30). A
    lifetime budget counts as what is left ÷ the days left.
  - A campaign can be submitted, and paused campaigns resume, with at least
    one day of coverage. The warning shows below three days. Campaigns pause
    below one day.
  - "Zero coverage" and "24-hour minimum" are treated as the same rule.
- **Alternative:** require three days of coverage to submit, so no campaign
  starts with the warning already showing.
- **Decided 2026-12-13:** the default (one day of coverage to submit).

#### Q10. How many creatives a campaign can have (M3, M7) — decided 2026-12-13

- **The SRS says:** a pool has one creative (§6.2), but the brief lists
  "creatives" (§4.1).
- **Default:** one creative for a dark-page campaign, so that it can pool. A
  connected-page campaign, which never pools, can have several.
- **Decided 2026-12-13:** the default.

#### Q11. How a broker's own page is connected (M3) — decided 2026-12-13

- **The SRS says:** a campaign can run under the broker's connected Instagram
  or Facebook page (FR-4.3, FR-4.4). It doesn't say how the page is
  connected.
- **Default:** the owner types the page handle and staff verify it during
  review. Connecting the page by signing in with Meta comes with the Meta
  integration.
- **Decided 2026-12-13:** the default.

#### Q12. When a campaign becomes Live (M4) — decided 2026-12-13

- **The SRS says:** Live means "approved and delivering" (§3.1). The brief
  tells the agent to create the campaign paused, then activate it and report
  the ad set ID (§4.1).
- **Default:** approval alone doesn't make a campaign Live. It becomes Live
  when the media buyer records the Meta ad set ID. Until then the broker
  sees AI Building. The four-hour SLA covers the decision only.
- **Decided 2026-12-13:** the default.

#### Q13. Review queue details (M4, M8) — decided 2026-12-13

- **(a) Broker media uploads.** The SRS says they need Content Manager
  approval (FR-5.8, FR-5.9) and enter the single review queue (FR-6.1), while
  the §2.2 matrix gives task approval to Platform Admin, Media Buying Lead
  and Media Buyer. **Default:** media-upload tasks are decided by the people
  who manage the creative library (Content Manager and Platform Admin).
  Campaign tasks are decided by the matrix roles.
- **(b) Escalation.** The SRS says tasks "near breach" escalate to the Media
  Buying Lead (FR-6.7). **Default:** when one hour is left.
- **(c) Silver "priority AI launch queueing"** (§3.5). **Default:** tasks from
  Silver and higher offices are listed ahead of Bronze tasks. The four-hour
  limit stays the same for everyone.
- **Decided 2026-12-13:** the default.

#### Q14. Who in an office sees which leads (M5) — decided 2026-12-13

- **The SRS says:** a team member "works assigned leads" (§2.1), but a lead
  is stored against the office only (§6.2).
- **Default:** leads are assigned to a person. The owner sees every lead of
  the office and assigns them. A team member sees only their own. The office
  can switch on automatic assignment in turn, so that a new lead doesn't
  wait for the owner.
- **Alternative:** every member sees every lead of the office.
- **Decided 2026-12-13:** the default.

#### Q15. Organic lead batches (M5) — decided 2026-12-13

- **The SRS says:** media buyers upload organic lead batches (§2.1). It
  doesn't say who receives them.
- **Default:** the media buyer picks the campaign or pool when uploading. A
  batch for a pool goes through the same weighted draw, lead by lead. What
  organic leads cost is part of Q4.
- **Decided 2026-12-13:** the default.

#### Q16. Spend above the budget (M6) — decided 2026-12-13

- **Background:** Meta treats an ad set's daily budget as an average over the
  week. Its published rule lets one day run up to 75% above the daily
  budget, with the week limited to seven times the daily budget
  ([summary](https://www.jonloomer.com/qvt/increased-budget-flexibility/);
  check Meta's "About daily budgets" help page for the current rule). Spend
  can also run above the brokers' budgets when a pool member pauses and the
  ad set budget is lowered late.
- **The SRS says:** total charged = actual spend × 1.26 (FR-8.7). The daily
  budget is a cap (section 3). On such a day both can't hold.
- **Default:** a broker is never charged above their cap. The platform bears
  the excess, and the internal finance page shows it.
- **Alternative:** the excess is charged on later days of the same week when
  spend is under the cap.
- **Changed 2026-12-13: the alternative.** Spend above a broker's cap is
  charged on later days of the same week when spend is under the cap. What
  is still above the week's caps at its end is borne by the platform and
  shown on the internal finance page.
- **Assumed, to confirm:** a week runs Monday to Sunday, Cairo time.

#### Q17. Which wallet pays when an office holds both currencies (M6) — decided 2026-12-13

- **The SRS says:** EGP and USD are kept separately and never converted on
  deposit (FR-8.1). It doesn't say which is charged first.
- **Default:** EGP first, then USD for the rest. An office can switch the
  order.
- **Decided 2026-12-13:** the default.

#### Q18. The official exchange rate (M6) — decided 2026-12-13

- **The SRS says:** charges use "the official USD/EGP rate" of the day (§3.4,
  FR-8.13), and Finance manages daily rates (§2.1).
- **Default:** the Finance Manager enters one rate a day, and the system
  does not fetch it. A day's charge waits until that day's rate is entered,
  and Finance gets an alert when a rate is missing.
- **Needed from the business:** which published rate counts as official (for
  example the Central Bank of Egypt's), and whether it is the buy, sell or
  mid rate.
- **Decided 2026-12-13:** the Central Bank of Egypt's USD **sell** rate,
  entered daily by the Finance Manager.

#### Q19. Refunds (M6) — decided 2026-12-13

- **The SRS says:** the Finance Manager handles refunds (§2.1). Nothing
  else.
- **Default:** Finance can credit the wallet to reverse a charge, or record
  a withdrawal when money is returned to the broker by bank transfer outside
  the system. Both need a reason.
- **Decided 2026-12-13:** the default.

#### Q20. Notifications (M4 onward) — decided 2026-12-13

- **The SRS says:** alerts and escalations exist (FR-8.11, FR-6.7), but it
  names no channel.
- **Default:** a notice inside the app plus an email, for a new lead, a
  campaign that needs changes, low balance and paused campaigns, SLA
  escalation and payout maturity. SMS and WhatsApp are out of scope until
  asked for.
- **Decided 2026-12-13:** the default.

#### Q21. Pooling details (M7) — decided 2026-12-13

- **(a) Category campaigns.** The SRS defines a pool by creative, project
  and audience (FR-7.1), and a category campaign (FR-4.1) has no single
  project. **Default:** a category campaign on the dark page is not pooled
  and runs on its own ad set. **Alternative:** pool category campaigns that
  share area, unit type, audience and creative.
- **(b) Lifetime budgets.** The SRS draws by daily budget (FR-7.8).
  **Default:** a lifetime budget counts as the budget ÷ the scheduled days.
- **(c) The example brief.** The §4.1 example is a connected-page campaign
  that names a pool, while FR-7.2 says connected pages are never pooled.
  **Default:** follow FR-7.2; a brief for a connected page names no pool.
- **Decided 2026-12-13:** (b) and (c) as the default. **(a) Changed: the
  alternative.** Category campaigns on the dark page pool when they share
  area, unit type, audience and creative.

#### Q22. Feedback Score details (M8) — decided 2026-12-13

- **(a) Speed.** The SRS gives 25% for the average time to the first status
  update (FR-11.2), with no scale. **Default:** a lead scores 100 if it is
  first updated within one hour, falling in a straight line to 0 at 72
  hours. Speed is the average of those scores.
- **(b) Period.** The SRS gives none. **Default:** leads delivered in the
  last 90 days, as for tiers.
- **(c) Depth.** The SRS counts leads moved past Contacted into Serious,
  Site Visit or Not Interested. **Default:** a lead that reached Closed Won
  counts too.
- **Decided 2026-12-13:** the defaults, including Closed Won for depth.

#### Q23. Spend Tier details (M8) — decided 2026-12-13

- **(a) What counts as spend.** The SRS says "90-day spend (USD)".
  **Default:** what the wallet was charged in the last 90 days (displayed
  media cost plus service fee), less refunds. Charges paid in EGP count at
  their USD amount.
- **(b) When a tier change applies.** **Default:** tiers are recalculated
  every night, and the new tier, up or down, applies from the next day. This
  decides which service fee a Gold office pays.
- **(c) Below the score gate.** The SRS requires a score of 70 for Silver
  and above. **Default:** an office under 70 is Bronze, whatever it spends.
- **Decided 2026-12-13:** the defaults.

#### Q24. Disabled ad accounts (M9) — decided 2026-12-13

- **The SRS says:** when Meta disables an account, the affected campaigns
  are flagged and relaunched on a healthy one (FR-6.12).
- **Default:** staff mark the account disabled by hand at first; an
  automatic check through Meta can follow. The broker sees no change of
  state during the relaunch, because account health must not reach clients
  (§2.2). Their leads stop until the relaunch is done.
- **Decided 2026-12-13:** the default.

#### Q25. Developer metrics (M10) — decided 2026-12-13

- **The SRS says:** active brokers, live campaigns and leads by channel,
  without broker identities (§2.1).
- **Default:** "channel" means how the lead came in: platform page, broker's
  own page or organic upload. Figures cover the last 30 days. A count of
  brokers below three shows as "fewer than 3", so that one broker can't be
  picked out.
- **Decided 2026-12-13:** the default.

#### Q26. Who registers and who validates a sale (MX) — decided 2026-12-13

- **The SRS says:** the broker registers the sale and "admins" verify it
  (§5.1). The Broker Owner controls Project X contracts (§2.1).
- **Default:** the Broker Owner registers. Platform Admin and Finance
  Manager validate and approve. Both are new permissions, so other roles can
  be given them later.
- **Decided 2026-12-13:** the default.

#### Q27. The check collection voucher (MX) — decided 2026-12-13

- **The SRS says:** a voucher is generated at maturity (§5.1). It gives no
  content.
- **Default:** a printable page in Arabic and English with the office, sale
  reference, project, sale value, gross commission, deductions, net payout
  and maturity date.
- **Needed from the business:** an existing voucher, or its required
  wording, if there is one.
- **Decided 2026-12-13:** the default (our own printable page).

#### Q28. What an owner can do with their team (M1) — decided 2026-12-13

- **The SRS says:** the Broker Owner controls the organization and its team
  invitations (§2.1). It doesn't say whom an owner may invite or manage.
- **Default:**
  - An owner invites people as Broker Team Members. Other owners are added
    by LeadsHub staff in the admin.
  - An owner can deactivate, reactivate and give campaign access to team
    members. They can't change their own account or another owner's (anyone
    who can manage the team).
  - An invited person signs in with their email address. The invitation link
    works once, for 3 days (Django's default), and the owner can send a new
    one at any time.
  - A deactivated person is signed out on their next page load or live
    action, and their campaign access is kept for when they are reactivated.
- **Decided 2026-12-13:** the default.

#### Q29. The creative library (M2) — decided 2026-12-13

- **The SRS says:** brokers get ready-made assets (FR-5.2), tagged by
  developer, project, area, unit type, language, aspect ratio and offer end
  date (FR-5.3). Expired assets are hidden from the builder (FR-5.7).
- **Default:**
  - Everyone in a broker office can browse the library and open or download
    its files, not only people who can run campaigns.
  - An offer runs through its end date (Cairo time) and is hidden from the
    next day. An asset with no end date never expires.
  - An asset tagged with a project takes the project's area and developer.
    An asset with no project belongs to its whole area.
  - Files can be images, videos or zip bundles (carousels, landing pages), up
    to 100 MB. HTML and SVG files are refused, because they could run scripts
    on the site.
- **Decided 2026-12-13:** the default.

### 5.3 To start now: long lead times

These are not questions, but they take weeks outside the team's control.

- **Meta access (for M7).** Meta's Lead Ads guides say that reading leads
  needs App Review, including the `leads_retrieval` and `pages_manage_ads`
  permissions, and a verified business is usually required too. Start
  verification and review early, and check the current requirements in
  Meta's developer documentation
  ([webhooks guide](https://developers.facebook.com/documentation/ads-commerce/marketing-api/guides/lead-ads/quickstart/webhooks-integration),
  [retrieving leads](https://developers.secure.facebook.com/documentation/ads-commerce/marketing-api/guides/lead-ads/retrieving)).
- **Fawry merchant account (for M6).**
- **Card processor (for M6).** Ask whether it can charge and settle in USD in
  Egypt. FR-8.1 depends on it. If it can't, USD top-ups start as bank wire
  only.
- **The accountant (for MX).** See Q5.
- **Benchmark costs per lead (for M3).** See Q8.

Until Meta access arrives, M7 runs against a stand-in. Leads downloaded from
Meta as a file can be loaded through the M5 upload and go through the same
draw, which allows a pilot without the 60-second delivery.

## 6. Infrastructure, added when first needed

| What | When | Why |
|---|---|---|
| Email backend | M1 (done) | Invitations and notices |
| File storage, with private files behind a permission check | M2 (done) | Creatives, broker uploads and sale contracts |
| Job runner and scheduler (done, django-q2) | M4 | SLA escalation first; later expiry, coverage, the daily charge, tiers and payout maturity |
| Production deployment | before real brokers | The Docker setup is for testing only |

- **Job runner (decided at M4):** django-q2, for both the task queue and
  the scheduled jobs (`leadshub/jobs.py`). Tasks wait in PostgreSQL (the
  ORM broker), so no Redis commands are spent polling: Celery was the
  first proposal, but its worker and beat poll Redis without pause, and
  Upstash bills per command. One `manage.py qcluster` process runs the
  workers and the scheduler: the `jobs` process on Fly, the `jobs`
  service in Docker, `make jobs` locally. Emails already go through the
  queue. Each task must be safe to run twice (failed tasks are retried).
  If the queue outgrows PostgreSQL, django-q2 switches to Redis in
  settings (`Q_CLUSTER`).
- **djust built-ins to check before writing helpers** (AGENTS.md, "New
  helpers"): `WizardMixin`, `UploadMixin`, `push_to_view` and the tenant
  managers all ship in the installed 1.2.8.

## 7. Out of scope until the SRS says more

- **E-invoices.** Named in the Finance Manager role (§2.1), with no
  requirement behind it.
- **Google Ads.** Named once in §1.
- **Platinum benefits.** Custom creative production and benchmark reports
  (§3.5) have no detail.
- **Lead export for brokers**, and rules for how long lead contact details
  are kept.
- **SMS and WhatsApp notifications.**
- **Reading spend and account health from Meta automatically.** Staff enter
  both at first.

## 8. Keeping this file current

- When a milestone ships, mark it in the section 2 table.
- When the business answers a question, write the answer into `SRS.md`,
  update the milestone and delete the question here.
- A new open point found while building goes into section 5 with the next
  number.
