"""The roles and permissions matrix (SRS §2.1, §2.2), in one place.

Each role is a Django ``Group`` with a ``RoleProfile`` (bilingual name,
audience). ``sync_role_groups()`` runs after every ``migrate`` and gives each
essential role the permissions in ``ROLE_PERMISSIONS`` when it is first created.
After that the database is the source of truth: a Platform Admin can add and
remove permissions on any role in the admin.

Views check the capabilities with Django's native permission API, e.g.
``permission_required = "accounts.run_campaigns"`` or
``user.has_perm("accounts.manage_wallet")``.

Every page declares the capability it needs (``permission_required``), and
each audience has its own entry capability:

- internal staff: ``access_back_office`` (back office and Django admin)
- broker offices: ``access_client_portal``. A developer's office is one of
  them (ROADMAP Q31, decided 2026-12-13): its owner also holds the
  "Developer" role, which adds the view of the developer's own projects
  (``view_project_metrics``).

A user may hold any number of roles, all from one audience (``role_errors``),
so internal staff never reach client pages and clients never reach the back
office.

Roles are dynamic: the essential roles below are created from code (their
names and audiences are fixed; their permissions can be changed in the
admin), and a Platform Admin can add custom roles in the admin (``RoleProfile``),
choosing an audience and permissions allowed for it
(``AUDIENCE_PERMISSIONS``). A custom role gets its audience's entry
capability automatically.

A role can build on another (``ROLE_INCLUDES``). A Media Buyer is promoted to
team leader by adding the Media Buying Lead role, which has every Media Buyer
capability plus the lead's own.

"Conditional" in the matrix (Broker Team Member → create & run campaigns)
means the Broker Owner grants ``accounts.run_campaigns`` to that user
directly (``user.user_permissions``); the team role does not include it.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _

# Capability codename → label. Declared on ``accounts.Capability``.
CAPABILITIES = [
    ("view_internal_financials", _("View actual ad spend and media margin")),
    ("review_campaign_tasks", _("Approve or reject campaign tasks")),
    ("manage_master_data", _("Manage master data and ad accounts")),
    ("manage_fx_and_pricing", _("Manage FX rates and price overrides")),
    ("run_campaigns", _("Create and run campaigns")),
    ("manage_wallet", _("Manage wallet and top up funds")),
    ("work_leads", _("Access and work assigned leads")),
    ("view_project_metrics", _("View aggregate project metrics")),
    ("manage_creative_library", _("Manage the creative library")),
    ("manage_team", _("Invite and manage office team members")),
    ("assign_campaign_tasks", _("Assign campaign tasks to media buyers")),
    ("manage_connected_accounts", _("Connect the office's own pages and ad accounts")),
    ("assign_leads", _("See all of the office's leads and assign them")),
    ("upload_lead_batches", _("Upload organic lead batches")),
    # Entry to each audience's pages.
    ("access_back_office", _("Open the internal back office")),
    ("access_client_portal", _("Open the broker client portal")),
]


class Role(models.TextChoices):
    """Values are the Django group names."""

    PLATFORM_ADMIN = "Platform Admin", _("Platform Admin")
    MEDIA_BUYING_LEAD = "Media Buying Lead", _("Media Buying Lead")
    MEDIA_BUYER = "Media Buyer", _("Media Buyer")
    CONTENT_MANAGER = "Content Manager", _("Content Manager")
    FINANCE_MANAGER = "Finance Manager", _("Finance Manager")
    BROKER_OWNER = "Broker Owner", _("Broker Owner")
    BROKER_TEAM_MEMBER = "Broker Team Member", _("Broker Team Member")
    # ROADMAP Q31: held by the owner of a developer's office, besides Broker Owner.
    DEVELOPER = "Developer", _("Developer")


class Audience(models.TextChoices):
    """Who a role is for. Each audience has its own pages and entry capability."""

    INTERNAL = "internal", _("Internal staff")
    CLIENT = "client", _("Broker office")


# The capability every role of an audience gets, which opens its pages.
AUDIENCE_ENTRY = {
    Audience.INTERNAL: "accounts.access_back_office",
    Audience.CLIENT: "accounts.access_client_portal",
}

INTERNAL_ROLES = frozenset(
    {
        Role.PLATFORM_ADMIN,
        Role.MEDIA_BUYING_LEAD,
        Role.MEDIA_BUYER,
        Role.CONTENT_MANAGER,
        Role.FINANCE_MANAGER,
    }
)
CLIENT_ROLES = frozenset({Role.BROKER_OWNER, Role.BROKER_TEAM_MEMBER, Role.DEVELOPER})

SYSTEM_ROLE_AUDIENCE = {
    **{role: Audience.INTERNAL for role in INTERNAL_ROLES},
    **{role: Audience.CLIENT for role in CLIENT_ROLES},
}

_CATALOG_ADMIN = [
    f"catalog.{action}_{model}"
    for model in ("developer", "project", "area", "unittype", "audiencepreset")
    for action in ("view", "add", "change", "delete")
]

# The creative library in the admin (SRS §2.1 Content Manager, §3.2).
_CREATIVE_LIBRARY = [
    f"creatives.{action}_creative" for action in ("view", "add", "change", "delete")
]

# Checking the pages and ad accounts brokers connect, in the admin (SRS §2.2:
# "Manage master data & ad accounts").
_CONNECTED_ACCOUNTS_ADMIN = [
    f"campaigns.{action}_connectedaccount" for action in ("view", "change")
]

# The campaigns media buyers create from brokers' requests, in the admin
# (ROADMAP Q30). Read only: they are created from the review task page. They
# show the ad spend cap and ad account, so only roles that may see actual ad
# spend get them (SRS §2.2).
_PLATFORM_CAMPAIGNS_ADMIN = ["campaigns.view_platformcampaign"]

# Campaign pools in the admin (FR-7.1, FR-7.3): buyers see them; pausing or
# ending one is for the lead and the admin.
_POOLS_VIEW = ["campaigns.view_campaignpool"]
_POOLS_CHANGE = ["campaigns.change_campaignpool"]

# The platform's ad accounts in the admin (FR-6.10 to FR-6.12; ROADMAP M9).
# Buyers see them; adding and editing them, and their health history, is for
# whoever manages master data. Marking one disabled also needs
# manage_master_data (adops.services). Relaunches are read only.
_AD_ACCOUNTS_VIEW = ["adops.view_adaccount", "adops.view_businessmanager", "campaigns.view_relaunch"]
_AD_ACCOUNTS_CHANGE = [
    "adops.add_adaccount",
    "adops.change_adaccount",
    "adops.add_businessmanager",
    "adops.change_businessmanager",
    "adops.view_healthchange",
]

# Lead routing in the admin (FR-7.6, FR-7.9): leads waiting for their
# campaign, the draw log and the organic batches. Read only; "route again"
# also needs manage_master_data (leads.services.route_again).
_ROUTING_ADMIN = [
    "leads.view_inboundlead",
    "leads.view_routingdrawlog",
    "leads.view_leadbatch",
]

# Background jobs in the admin (leadshub/admin.py): schedules, finished and
# failed tasks, and what is waiting. Retrying a failed task needs change.
_BACKGROUND_JOBS = [
    "django_q.view_schedule",
    "django_q.view_success",
    "django_q.view_failure",
    "django_q.change_failure",
    "django_q.delete_failure",
    "django_q.view_ormq",
]

# Meta Business Managers and ad accounts (US-META-01, FR-6.10, FR-6.11).
# Platform Admin: full CRUD on both, plus Sync and deactivate. The Media
# Buying Lead only reads, since they spread campaigns across the accounts.
_AD_CHANNELS_VIEW = [
    f"ad_channels.view_{model}" for model in ("metabusinessmanager", "metaadaccount")
]
_AD_CHANNELS_ADMIN = [
    *_AD_CHANNELS_VIEW,
    "ad_channels.add_metabusinessmanager",
    "ad_channels.change_metabusinessmanager",
    "ad_channels.add_metaadaccount",
    "ad_channels.change_metaadaccount",
    "ad_channels.delete_metabusinessmanager",
    "ad_channels.delete_metaadaccount",
]

# Creating roles and giving them to people, in the admin (SRS §2.1 Platform Admin).
_ROLE_ADMIN = [
    "accounts.view_user",
    "accounts.add_user",
    "accounts.change_user",
    *[f"accounts.{action}_roleprofile" for action in ("view", "add", "change", "delete")],
    *[f"accounts.{action}_membership" for action in ("view", "add", "change", "delete")],
    # Onboarding a brokerage: open its office and invite its owner (ROADMAP M1).
    # Offices are never deleted from the admin.
    "accounts.view_brokeroffice",
    "accounts.add_brokeroffice",
    "accounts.change_brokeroffice",
]

# What a role of each audience may be given. Client roles can never get
# internal capabilities such as actual ad spend (SRS §2.2).
AUDIENCE_PERMISSIONS = {
    Audience.INTERNAL: frozenset(
        {
            "accounts.view_internal_financials",
            "accounts.review_campaign_tasks",
            "accounts.assign_campaign_tasks",
            "accounts.manage_master_data",
            "accounts.manage_fx_and_pricing",
            "accounts.run_campaigns",
            "accounts.manage_wallet",
            "accounts.view_project_metrics",
            "accounts.manage_creative_library",
            "accounts.upload_lead_batches",
            *_CATALOG_ADMIN,
            *_AD_CHANNELS_ADMIN,
            *_CREATIVE_LIBRARY,
            *_CONNECTED_ACCOUNTS_ADMIN,
            *_PLATFORM_CAMPAIGNS_ADMIN,
            *_POOLS_VIEW,
            *_POOLS_CHANGE,
            *_AD_ACCOUNTS_VIEW,
            *_AD_ACCOUNTS_CHANGE,
            *_ROUTING_ADMIN,
            *_ROLE_ADMIN,
            *_BACKGROUND_JOBS,
        }
    ),
    Audience.CLIENT: frozenset(
        {
            "accounts.run_campaigns",
            "accounts.manage_wallet",
            "accounts.work_leads",
            "accounts.assign_leads",
            "accounts.manage_team",
            "accounts.manage_connected_accounts",
            # ROADMAP Q31: a developer's office sees its own projects' figures.
            "accounts.view_project_metrics",
        }
    ),
}

# The essential roles. Their permissions are fixed here; custom roles are
# made in the admin (accounts.RoleProfile).
ROLE_PERMISSIONS = {
    Role.PLATFORM_ADMIN: [
        "accounts.view_internal_financials",
        "accounts.review_campaign_tasks",
        "accounts.manage_master_data",
        "accounts.manage_fx_and_pricing",
        "accounts.run_campaigns",
        "accounts.manage_wallet",
        "accounts.view_project_metrics",
        "accounts.manage_creative_library",
        "accounts.assign_campaign_tasks",
        "accounts.upload_lead_batches",
        *_CATALOG_ADMIN,
        *_CREATIVE_LIBRARY,
        *_CONNECTED_ACCOUNTS_ADMIN,
        *_PLATFORM_CAMPAIGNS_ADMIN,
        *_POOLS_VIEW,
        *_POOLS_CHANGE,
        *_AD_ACCOUNTS_VIEW,
        *_AD_ACCOUNTS_CHANGE,
        *_ROUTING_ADMIN,
        *_AD_CHANNELS_ADMIN,
        *_ROLE_ADMIN,
        *_BACKGROUND_JOBS,
    ],
    # Plus everything a Media Buyer has (ROLE_INCLUDES).
    Role.MEDIA_BUYING_LEAD: [
        "accounts.manage_master_data",
        "accounts.assign_campaign_tasks",
        *_CATALOG_ADMIN,
        *_CONNECTED_ACCOUNTS_ADMIN,
        *_POOLS_CHANGE,
        *_AD_ACCOUNTS_CHANGE,
        *_ROUTING_ADMIN,
        *_AD_CHANNELS_VIEW,
    ],
    Role.MEDIA_BUYER: [
        "accounts.view_internal_financials",
        "accounts.review_campaign_tasks",
        "accounts.view_project_metrics",
        "accounts.upload_lead_batches",
        *_PLATFORM_CAMPAIGNS_ADMIN,
        *_POOLS_VIEW,
        *_AD_ACCOUNTS_VIEW,
    ],
    Role.CONTENT_MANAGER: [
        "accounts.manage_creative_library",
        *_CREATIVE_LIBRARY,
    ],
    Role.FINANCE_MANAGER: [
        "accounts.view_internal_financials",
        "accounts.manage_fx_and_pricing",
        "accounts.manage_wallet",
        "accounts.view_project_metrics",
        *_PLATFORM_CAMPAIGNS_ADMIN,
    ],
    Role.BROKER_OWNER: [
        "accounts.run_campaigns",
        "accounts.manage_wallet",
        "accounts.work_leads",
        # ROADMAP Q14 (CONFIRM): the owner sees every lead and assigns them.
        "accounts.assign_leads",
        "accounts.manage_team",
        # SRS §2.1: the owner controls the office's connected social pages.
        "accounts.manage_connected_accounts",
    ],
    Role.BROKER_TEAM_MEMBER: [
        "accounts.work_leads",
    ],
    # ROADMAP Q31: the projects view of a developer's office. The pages also
    # need the office to be linked to its developer (accounts.selectors).
    Role.DEVELOPER: [
        "accounts.view_project_metrics",
    ],
}


# A role on the left also has every capability of the roles on the right.
ROLE_INCLUDES = {
    Role.MEDIA_BUYING_LEAD: [Role.MEDIA_BUYER],
}


def role_permissions(role):
    """All permission names of an essential role: its own, its included roles', and its entry."""
    role = Role(role)
    names = set(ROLE_PERMISSIONS[role])
    for included in ROLE_INCLUDES.get(role, ()):
        names |= role_permissions(included)
    names.add(AUDIENCE_ENTRY[SYSTEM_ROLE_AUDIENCE[role]])
    return names


def _audience_of(role):
    """The audience of an essential ``Role`` (or its name) or of a role ``Group``."""
    if isinstance(role, str):
        return SYSTEM_ROLE_AUDIENCE[Role(role)]
    profile = getattr(role, "role_profile", None)
    return profile.audience if profile is not None else None


def role_errors(roles):
    """Why these roles can't be given to one user (empty list if they can).

    ``roles`` are essential ``Role`` values or role ``Group`` objects. A user
    may hold any number of roles, all from one audience.
    """
    audiences = {_audience_of(role) for role in roles} - {None}
    if len(audiences) > 1:
        return [_("A user's roles must all be internal or all broker roles.")]
    return []


def permissions_for(names):
    """``Permission`` objects for ``app_label.codename`` names."""
    from django.contrib.auth.models import Permission
    from django.db.models import Q

    query = Q(pk__in=[])
    for name in names:
        app_label, codename = name.split(".")
        query |= Q(content_type__app_label=app_label, codename=codename)
    return Permission.objects.filter(query)


# Permissions a role must keep whatever is edited in the admin, so nobody
# locks the platform out of managing roles and users.
REQUIRED_PERMISSIONS = {
    Role.PLATFORM_ADMIN: frozenset(
        {
            "accounts.view_user",
            "accounts.change_user",
            "accounts.view_roleprofile",
            "accounts.change_roleprofile",
        }
    ),
}


def sync_role_groups(**kwargs):
    """Create any missing essential role, with its default permissions.

    Connected to ``post_migrate``, so it also runs when the test database is
    created. The database is the source of truth: an existing role keeps the
    permissions set in the admin and only gets back what it must always have
    (its audience entry and ``REQUIRED_PERMISSIONS``). Custom roles are left
    alone. ``manage.py reset_role_permissions`` restores the defaults.
    """
    from django.contrib.auth.models import Group
    from django.utils import translation

    from .models import RoleProfile

    for role in Role:
        names = role_permissions(role)
        defaults = list(permissions_for(names))
        if len(defaults) != len(names):
            # Not all created yet (partial migrate); the next migrate completes it.
            return
        group, created = Group.objects.get_or_create(name=role.value)
        if created:
            group.permissions.set(defaults)
        else:
            must_keep = {AUDIENCE_ENTRY[SYSTEM_ROLE_AUDIENCE[role]]}
            must_keep |= REQUIRED_PERMISSIONS.get(role, frozenset())
            group.permissions.add(*permissions_for(must_keep))
        with translation.override("en"):
            name_en = str(role.label)
        with translation.override("ar"):
            name_ar = str(role.label)
        RoleProfile.objects.update_or_create(
            group=group,
            defaults={
                "name_en": name_en,
                "name_ar": name_ar,
                "audience": SYSTEM_ROLE_AUDIENCE[role],
                "is_system": True,
            },
        )


def reset_role_permissions(roles=None):
    """Put essential roles (all, or the given ones) back to the defaults above."""
    from django.contrib.auth.models import Group

    for role in roles or list(Role):
        role = Role(role)
        Group.objects.get(name=role.value).permissions.set(
            permissions_for(role_permissions(role))
        )
