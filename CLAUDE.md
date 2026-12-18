# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

The project rules (stack, UI, djust specifics, the permission checklist for new
pages and actions, and "every task ships with tests") are in AGENTS.md and
apply to every change:

@AGENTS.md

Requirements are in `docs/SRS.md`. Cite its `FR-x.y` / § IDs in code, tests
and commits.

## Commands

All Python runs from `.venv` (`.venv/bin/python`). Settings read `.env`.

| Task | Command |
|---|---|
| Install Python and npm packages | `make install` |
| Build CSS and run the dev server (uvicorn, port 8000, reload) | `make dev` |
| Rebuild Tailwind CSS (`static/css/output.css`, not in git) | `make css` / `make css-watch` |
| Apply migrations (also creates missing essential roles) | `make migrate` |
| Reset essential roles to their default permissions | `.venv/bin/python manage.py reset_role_permissions ["Media Buyer" …]` |
| Full test suite | `make test` |
| One app / class / test | `.venv/bin/python manage.py test accounts.tests.CustomRoleTests.test_names_must_be_unique` |
| djust and Django checks | `make check`. The `djust.C401` watchdog warning is known and dev-only. |
| Extract and compile Arabic translations | `make messages` (then fill the empty `msgstr` in `locale/ar/LC_MESSAGES/django.po` and run it again) |
| Task queue and scheduled jobs (django-q2; `leadshub/jobs.py`) | `make jobs` (`manage.py qcluster`). With `DEBUG` on, queued tasks run at once without it (`Q_SYNC`); the schedules need it. |
| Demo data (idempotent) | `.venv/bin/python manage.py seed_demo`: every login uses `demo-pass-123`. Brokers: `demo`, `sara`. Internal: `platform`, `lead`, `buyer`, `content`, `finance`. |
| Send a test email through the configured SMTP server (Mailtrap sandbox in development; settings in `.env.example`) | `make test-email TO=you@example.com` |
| Deploy to Fly.io by hand (pushes to `master` deploy through `.github/workflows/deploy.yml` after the tests pass; setup in `docs/DEPLOY.md`) | `make fly-deploy` |
| Local S3-compatible storage for uploads (RustFS in Docker, then the bucket) | `make storage-up` |
| Create the uploads bucket if missing (local S3 servers only) | `.venv/bin/python manage.py ensure_storage_bucket` |
| Tests against PostgreSQL in Docker | `make docker-test` |
| App in Docker on :8000 (migrate, seed, serve) | `make docker-up` / `make docker-down` |
| Docker image rebuild (automatic in `docker-up`, `docker-test` and `docker-migrate` when `requirements.txt` or the `Dockerfile` changed; code is mounted and reloads by itself) | `make docker-build` |
| Docker: apply new migrations / follow server and CSS logs | `make docker-migrate` / `make docker-logs` |

Tests need a local PostgreSQL database `leadshub` (`createdb leadshub`).
Django creates `test_leadshub` itself.

## Meta integration map

`docs/META_INTEGRATION_MAP.md` is the source of truth for the Meta
integration: what is set up by hand in Meta's UIs, what our code does
through the API, permissions, and open gaps.

- Any change that touches Meta (a new API call, a new permission, a new
  manual setup step, a step moved from manual to API, a webhook change)
  updates that file in the same change.
- When unsure whether a Meta step can be automated, check Meta's docs
  through the Meta MCP (below) and record the answer there.

## Meta devtools MCP

The `meta-devtools` MCP server and its `devtools:*` skills read Meta's
developer docs and the LeadsHub Meta app's live state. Use them instead of
answering from memory whenever work touches Meta (`ad_channels/`,
`campaigns/integrations/meta.py`, `leads/webhooks.py`, `adops` Connect).
If its tools ask for sign-in, run `mcp__meta-devtools__authenticate` first.

| When | Use |
|---|---|
| Writing or changing a Graph / Marketing API call (paths, fields, params, payloads) | `devtools:search-docs`, then `devtools:search-code-examples` for the exact request and response |
| A `MetaError` or Meta error code (100, 200, 613, 1487…) in a test, log, `InboundLead.error` or `MetaLaunch` | `devtools:debug-errors` (keep showing staff Meta's full text, `describe_error`) |
| Code 190/102, an expired token or missing scopes | `devtools:debug-access-token`. Never paste a token into the chat or a tool: the developer inspects it themselves |
| Leads don't arrive, the `leadgen` webhook or a Page subscription looks wrong | `devtools:debug-webhooks`; first-time setup: `devtools:webhook-setup` |
| Raising `META_API_VERSION` or the `facebook-business` SDK, deprecated fields, rate limits | `devtools:api-health` (then check the changelog for every call in `meta_ads/client.py`) |
| New permissions in the Facebook Login configuration (`leads_retrieval`, `pages_manage_metadata`, …), App Review, going Live | `devtools:app-review-prep`; overall state: `devtools:app-health-check`, `devtools:compliance-check` |

Rules:

- **Read freely, change only with the user's OK.** Subscribing webhooks,
  changing app settings, sending test payloads or anything else that changes
  the Meta app is outward-facing: ask first, naming the action and target.
- **Never send secrets or personal data**: no tokens, `META_APP_SECRET`,
  lead names, phones or emails. IDs (app, Page, ad account, ad set) are fine.
- **Tests never call Meta**, through the MCP or otherwise (`FakeMeta`,
  `FakeMetaLauncher`). Use the MCP to make the fakes answer what Meta
  really answers.
- When the docs settle a decision, cite the page in the code's docstring or
  in `docs/INTEGRATION_GUIDE.md`.

## Architecture

Django 5.2 with djust 1.3.6. Pages are djust LiveViews, rendered first over
HTTP and then kept live over a WebSocket (channels, served by uvicorn from
`leadshub/asgi.py`). The project package is `leadshub/`, which also holds the
live views and base templates. The domain apps:

- **`accounts/`**: users, tenants and access control.
  - `User` (custom `AUTH_USER_MODEL`).
  - `BrokerOffice` is the tenant. `Membership` links a user to one office.
  - `RoleProfile` is a Django `Group` with an English and Arabic name and an
    audience.
  - `Capability` is an unmanaged model that only carries the custom
    permissions.
  - `services.py` holds the office team rules (invite, deactivate, campaign
    access, opening an office from the admin). Each function takes the person
    acting and refuses what they may not do. `selectors.py` holds the reads,
    such as `office_members()` with the flags the team page shows.
  - Invitations: an account is created with no usable password, and the
    emailed link is a Django password-reset token.
    `accounts.views.AcceptInvitationView` sets the password and signs the
    person in. The sign-in name is the email address in lower case.
  - Self sign-up (`/register/`, ROADMAP Q6): `services.register_office`
    creates a `BrokerOffice` with status *pending*, an `OfficeRegistration`
    and an applicant with no role. They confirm their email
    (`accounts.tokens`), then staff approve or reject the office with the
    admin's list actions (`approve_registrations` / `reject_registrations`).
    Approval gives the applicant the Broker Owner role. Until then `home`
    sends them to `/register/status/`. Emails go out in the sign-up's
    language.
- **`catalog/`**: bilingual master data (Developer, Area, UnitType, Project,
  AudiencePreset) on the abstract `BilingualNamed` (`name_en`/`name_ar`,
  `display_name`). Other apps read it through `catalog/selectors.py`.
- **`campaigns/`**: the campaign builder (SRS §3.1, ROADMAP M3).
  - ROADMAP Q30: the broker's `Campaign` is a **campaign request** (the pages
    say so; the model keeps its name). A media buyer creates the real
    campaign on Meta or Google and records it as a `PlatformCampaign`
    (internal, one per request, admin read only).
  - ROADMAP Q2: the budget caps the media cost the broker sees.
    `campaigns/pricing.py` gives the platform cap (budget ÷ 1.16, internal)
    and the broker's fee and total.
  - `Campaign` belongs to an office. Its six states change only through
    model methods listed in `TRANSITIONS` (`submit()`, `go_live()`, …); any
    other change raises `InvalidTransition`.
  - `services.py` holds the rules; each takes the person acting, refuses
    another office's campaign (`PermissionDenied`) and needs `run_campaigns`
    to change one. Only Draft and Needs Changes campaigns change.
  - The builder is one live view per step (`campaigns/views.py`), so the
    step is in the URL and every step saves the draft. Steps follow the
    product prototype: type, target (with channel and destination),
    creative, audience (with goal), budget and run.
  - Staff pause, resume and end a campaign on Meta from "Campaigns on the
    networks" in the admin (`services.switch_delivery`, capability
    `manage_live_campaigns`: Platform Admin, Media Buying Lead). Meta goes
    first; the request then moves Live ⇄ Paused or to Ended. Refused for
    pool members, halted campaigns and ones not built from LeadsHub
    (`AdPlatformClient.can_switch`). A pool is switched as a whole from
    "Pools" (`services.switch_pool`): Meta first, then the pool and every
    member request; a pool whose ad set LeadsHub didn't build is refused
    (`AdPlatformClient.built_campaign`).
  - `ConnectedAccount`: the office's own Instagram, Facebook and Google
    accounts, managed on `/portal/pages/` (`manage_connected_accounts`).
  - Meta and Google plug in at `campaigns/integrations/` through
    `settings.AD_PLATFORM_CLIENTS`; until then a manual client makes no
    calls. See `docs/INTEGRATIONS.md`.
- **`reviews/`**: the back-office review queue (SRS §4.1, ROADMAP M4).
  - Run (`campaigns.services.run_campaign`) opens a `ReviewTask`, due in
    four hours (FR-6.7). `services.py` holds who may assign, take, approve,
    reject and create the campaign; it calls `campaigns.services.send_back`
    and `record_platform_campaign` to move the request.
  - Approving writes an immutable `Brief` (`briefs.build`, the §4.1 keys).
  - `escalate_near_breach` runs every minute as a django-q2 schedule
    (`leadshub/jobs.py`).
  - Pages: `/back-office/queue/` and `/back-office/queue/<id>/`. Countdowns
    run in the browser (`static/js/countdown.js`).
- **`leads/`**: the CRM and lead routing (SRS §3.3, §4.3, §6.1; ROADMAP
  M5, M7).
  - Webhooks (`leads/webhooks.py`, public, checked by the network's secret)
    store each lead as an `InboundLead`, then `leads.tasks.process` routes
    it in the background. `campaigns.selectors.routing_candidates` finds the
    campaigns behind the routing ID (a `PlatformCampaign` or a
    `CampaignPool`'s members); `leads.routing` draws one by daily budget,
    replayable from the `RoutingDrawLog`. Unknown IDs wait (staging) until
    `record_platform_campaign` queues `route_waiting`.
  - Pipeline: `/portal/leads/` (live, new leads pushed to `office-<id>`) and
    `/portal/leads/<id>/`. `services.visible_leads` keeps a person in their
    office and, without `assign_leads`, to their own leads (ROADMAP Q14).
    `LeadEvent` and `RoutingDrawLog` are never changed.
  - Organic CSV batches: `/back-office/leads/upload/` (`upload_lead_batches`).
  - `campaigns/integrations/fake.py` stands in for the Graph API;
    `manage.py replay_sample_leads` runs sample leads in development.
- **`creatives/`**: the creative library (SRS §3.2).
  - `Creative.objects.usable()` is what brokers may see: published, with the
    offer still on.
  - The admin is for Content Managers.
  - `services.may_open_file` decides who opens a creative's file.
- **`adops/`**: the platform's own ad accounts (SRS §4.2, FR-6.10 to
  FR-6.12; ROADMAP M9). Internal only, never shown in the portal.
  - `BusinessManager`, `AdAccount` (code `ACC-xx`, health) and the
    unchangeable `HealthChange`. `PlatformCampaign` and `CampaignPool` link
    to an account.
  - `selectors.account_choices`: the spreading rule (least loaded healthy
    account first), shown on "Create campaign"; `spread()` is FR-6.11's
    minimum check, warned about in the queue and the admin.
  - `services.disable_account` (admin action, `manage_master_data`) halts
    what runs on the account (`campaigns.services.halt_on_account`; its leads
    wait in staging) and opens relaunch tasks (`reviews` kind `relaunch`).
    The buyer records the new ad set (`reviews.services.relaunch` →
    `campaigns.services.relaunch`, which keeps a `Relaunch` row so old IDs
    still route). `check_health` is scheduled; it does nothing until the
    integration writes `AdPlatformClient.account_health`.
  - Meta tokens (US-META-01): "Connect with Facebook" on the Business
    Manager admin (`adops/admin.py`, Facebook Login for Business) stores
    each one's system-user token encrypted (`BusinessManager.set_token`,
    `META_TOKEN_KEYS`) through `services.store_meta_token`, then loads
    every ad account of the business (`meta_sync.load_ad_accounts` →
    `services.load_meta_ad_accounts`: new ones healthy if active on Meta,
    otherwise disabled; known ones keep their health). Adding a Meta ad
    account by hand under a connected manager is checked against Meta. No
    schedule or Sync button loads accounts. Connect/Reconnect also
    subscribes every Page of the business to the `leadgen` webhook
    (`meta_sync.subscribe_pages`); nothing about Pages is stored, and
    "Build on Meta" refuses a Page Meta says isn't subscribed.
  - Deleting a Business Manager or an ad account (admin actions and each
    page's Delete, `services.delete_ad_accounts` /
    `delete_business_managers`) only sets `deleted_at`. It is refused, with
    every blocker named, while anything runs on it
    (`selectors.running_on`). Deleted rows are offered nowhere
    (`.alive()`) and read only; Connect/Reconnect or adding the same ID
    again brings them back.
  - Tests: `adops/test_utils.make_ad_account()`.
- **`ad_channels/`**: the Meta SDK code (US-META-01, US-META-02). Business
  Managers and ad accounts live in `adops`.
  - `meta_ads/client.py` wraps the facebook-business SDK; every error
    becomes `MetaError` with the token scrubbed (`token_invalid` only for an
    expired or revoked token). Its text is Meta's full explanation
    (`describe_error`: user title and message, blamed field, type, code,
    subcode, trace id); never show staff less. `meta_ads/sync.py` connects and checks
    tokens.
  - `build.py` builds a request on Meta (campaign, ad set, ads, paused, then
    on), saving each Meta ID on `MetaLaunch` as it comes back, so a failed
    build resumes or is discarded. Everything is named `MetaLaunch.meta_name`
    (`LH-C-0002 · <buyer's title> · <random key>`), fixed once the build
    starts, so a lookup after a lost reply finds only this build's objects. Spend is capped at
    `campaign.platform_budget_usd`; EGP accounts use `META_EGP_PER_USD`.
  - `campaigns/integrations/meta.py` (`MetaClient`) is the
    `AdPlatformClient` on top: `fetch_lead`, `account_health`, `launch`,
    `pause`, `resume`, `end`. On only when `META_APP_ID` is set and never
    in tests; tests choose it with `override_settings`.
  - "Build on Meta" is on the review task page
    (`reviews.services.build_on_network`, `reviews/_meta_build.html`).
  - Tests: `ad_channels/test_utils.py` (`FakeMeta`, `FakeMetaLauncher`,
    `make_connected_bm`); Meta is never called.
- **Developer offices** (ROADMAP Q31, M10): staff link a broker office to
  its developer in the admin (`accounts.services.link_developer`, which
  gives its owners the Developer role, `view_project_metrics`). The office
  sees `/portal/projects/` (404 without a link); staff see
  `/back-office/projects/`. `leadshub/figures.py` combines the catalog,
  campaigns and leads selectors into totals only; one or two active brokers
  show as "fewer than 3" to the developer.
- **Background work** (`leadshub/jobs.py`, django-q2): `enqueue()` queues a
  task; `SCHEDULES` lists the scheduled jobs, written to the database after
  every `migrate`. Tasks wait in PostgreSQL; `manage.py qcluster` (the `jobs`
  process on Fly) runs them and the schedules. Tests run tasks at once
  (`Q_CLUSTER["sync"]`). Staff see schedules and failed tasks in the admin.
- **Emails** (`leadshub/emails.py`): `send_after_commit()` sends every email
  in the LeadsHub layout (`leadshub/templates/email/`), as HTML with a
  plain-text copy, in the reader's language. AGENTS.md says how to add one.
- **Uploads** (`leadshub/files.py`): private storage, either S3 / RustFS or
  disk, chosen by the `AWS_*` settings. File URLs go through
  `PrivateFileView`, which asks the owning app's rule.

### Access control (read several files to see it whole)

- **Model** (`accounts/roles.py`): roles are Django groups, and what they
  grant are permissions called capabilities.
  - Each user belongs to one **audience**: internal or client (broker). Each
    audience has an entry capability that opens its pages:
    `access_back_office` or `access_client_portal`. A developer is a client
    office linked to its `catalog.Developer` (`BrokerOffice.developer`,
    ROADMAP Q31); its owner also holds the "Developer" role.
  - The eight essential roles (the `Role` enum and `ROLE_PERMISSIONS`, with
    `ROLE_INCLUDES` for lead ⊇ buyer) are created with default permissions
    by `sync_role_groups` on `post_migrate` (`accounts/apps.py`). After that
    the database is the source of truth: their permissions are edited in the
    admin, and `migrate` only restores each role's audience entry and
    `REQUIRED_PERMISSIONS`.
  - Custom roles exist only in the database. They are created in the admin
    through `RoleForm` (`accounts/admin.py`), which writes the group's
    permissions and is limited by `AUDIENCE_PERMISSIONS`.
  - `role_errors()` enforces one audience per user.
- **Pages** (`leadshub/views.py`, `leadshub/urls.py`): each LiveView sets
  `permission_required`, often a list (entry capability plus the page's own).
  It is enforced in three places:
  - on HTTP, through Django's `PermissionRequiredMixin`, which runs before
    `TenantMixin`, so other audiences get 403 rather than 404 (the project
    keeps Django's mixin; AGENTS.md says why);
  - on the WebSocket mount (djust's `check_view_auth`);
  - on every event (`LIVEVIEW_CONFIG["reauth_on_event"]`).
  Handlers that change data also carry `@live.permission_required(...)`.
- **Navigation:** `/` (`accounts.views.home`) and login both use
  `landing_url()` to send each audience to its own home:
  `/back-office/` or `/portal/`. One menu,
  `leadshub/navigation.py` (`MENU`), draws both the app's sidebar
  (`leadshub.context_processors.navigation`, live pages as `dj-navigate`
  links) and the admin's (`UNFOLD["SIDEBAR"]`): flat sections, each item
  shown to people who hold its capabilities, with Material Symbols icons
  (the admin's font, loaded by the app too). The app's sidebar is in
  `base.html`, always shown on laptops and a drawer on smaller screens
  (`static/js/sidebar.js`).
- **Admin** (`accounts/admin_site.py`): the admin site replaces the
  `django.contrib.admin` entry in `INSTALLED_APPS`. It lets users in by
  `access_back_office`, not `is_staff`, and sends sign-in to the app's login
  page.
- **Tenancy:** djust's `TenantMiddleware` and `TenantMixin` call
  `accounts.tenancy.resolve_office` to bind the user's office on both HTTP and
  WebSocket requests.
- **Test guards** in `leadshub/tests.py`:
  - `EveryPageIsGuardedTests` fails for any URL without a guard.
  - `PageAccessTests` checks every role against every page, and the WebSocket
    auth path through `djust.auth.core.check_view_auth`.

### Templates and i18n

- Two template engines are configured in `settings.TEMPLATES`. djust's Rust
  engine renders the app's templates and searches only its listed `DIRS`. A
  second `DjangoTemplates` engine renders the admin, which uses the Unfold
  (Tailwind) theme; djust's engine can't run Unfold's custom filters.
- Live templates extend `leadshub/templates/leadshub/base.html` and put the
  live region in `<div dj-root dj-view="leadshub.views.X">`.
- Live views also need their module listed in `LIVEVIEW_ALLOWED_MODULES`.
- `templates/403.html` is the translated "access denied" page.
- URLs come from `i18n_patterns` (`/en/`, `/ar/`).
  - `PageLanguageMixin` (`leadshub/live.py`) keeps WebSocket renders and
    event handlers in the page's language.
  - Build translated labels in `get_context_data()`, not `mount()`, so they
    follow the page language.
  - `leadshub/formats/ar` keeps Latin digit grouping for money.

### Testing helpers

- `accounts/test_utils.py`:
  - `make_user(username, *roles, office=None, **fields)` creates a user with
    password `pass-12345`.
  - `make_office(name, **fields)` creates a broker office.
- Live views are tested with `djust.testing.LiveViewTestClient`. Its
  `mount()` doesn't run auth checks, so test access over HTTP or with
  `check_view_auth`. It also doesn't bind the office, and its `render()`
  can't draw `{% live_form %}`. `leadshub/tests.py` shows the workarounds
  (`_team_client`, `render_with_patches()`) and a test of the real
  WebSocket consumer (`TeamPageOverTheSocketTests`).
- Emails go to `django.core.mail.outbox` once the transaction commits. Wrap
  the action in `self.captureOnCommitCallbacks(execute=True)`. The HTML copy
  is `message.alternatives[0][0]` (`EmailLayoutTests`).
- `creatives/test_utils.py`:
  - `TemporaryUploadsMixin` keeps a test class's uploads in a temporary
    folder.
  - `make_project()` and `make_creative()` build catalog data and a published
    image creative.


## Architecture Conventions

- **Views are thin.** Views handle HTTP concerns (serialization, permissions, status codes). Business logic lives in `services.py`.
- **Services contain business logic.** Services are plain Python functions or classes. They receive validated data from views and return domain objects.
- **Selectors for complex reads.** Read-heavy queries with joins, annotations, or filters go in `selectors.py`, not in views or services.
- **One app per domain.** Each Django app represents a bounded context. Apps communicate through services, not by importing each other's models directly.

```python
# views.py — thin view
class CreateOrderView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = CreateOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order = OrderService.create(user=request.user, **serializer.validated_data)
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)
```

```python
# services.py — business logic
class OrderService:
    @staticmethod
    def create(user: User, product_id: int, quantity: int) -> Order:
        product = Product.objects.get(id=product_id)
        if product.stock < quantity:
            raise InsufficientStockError(product.name)
        order = Order.objects.create(user=user, product=product, quantity=quantity)
        product.stock -= quantity
        product.save(update_fields=["stock"])
        send_order_confirmation.delay(order.id)
        return order
```

## Models

- Custom user model in `apps/users/models.py` extending `AbstractUser`
- Use `models.TextChoices` for enum fields
- Add `__str__`, `Meta.ordering`, and `Meta.verbose_name` on all models
- Use `update_fields` in `.save()` calls to avoid overwriting concurrent changes
- Index frequently queried fields with `db_index=True` or `Meta.indexes`

```python
class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        SHIPPED = "shipped", "Shipped"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="orders")
    product = models.ForeignKey("products.Product", on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "status"])]

    def __str__(self):
        return f"Order #{self.pk} — {self.status}"
```

## DRF Serializers

- Use `ModelSerializer` for standard CRUD
- Separate serializers for create/update vs. read (e.g., `CreateOrderSerializer`, `OrderSerializer`)
- Validate business rules in the serializer's `validate` method or in the service layer — not both
- Use `SerializerMethodField` sparingly — prefer annotations in selectors for computed fields

## Celery Tasks

- Tasks in `tasks.py` within each app
- Always use `.delay()` or `.apply_async()` — never call task functions directly
- Tasks should be idempotent (safe to retry)
- Use `@shared_task(bind=True, max_retries=3)` with exponential backoff
- Pass IDs to tasks, not full objects (objects cannot be serialized reliably)

```python
@shared_task(bind=True, max_retries=3)
def send_order_confirmation(self, order_id: int) -> None:
    try:
        order = Order.objects.select_related("user", "product").get(id=order_id)
        EmailService.send_confirmation(order)
    except Exception as exc:
        self.retry(exc=exc, countdown=2 ** self.request.retries)
```

## Testing

- Factory Boy factories in `tests/factories.py` within each app
- Use `@pytest.mark.django_db` on tests that touch the database
- Mock external services (email, payment) — never call real APIs in tests
- Aim for >80% coverage on services and views

## Git

- Conventional commits: feat:, fix:, chore:, refactor:
- Always include migrations in the same commit as model changes
- Run `python manage.py makemigrations --check` in CI to catch missing migrations

## Do NOT

- Do not put business logic in views or serializers — use services
- Do not import models from other apps directly — go through services or selectors
- Do not use `objects.raw()` or raw SQL unless the ORM genuinely cannot express the query
- Do not use `print()` — use Django's `logging` module
- Do not use `*` imports
- Do not modify migration files after they have been applied