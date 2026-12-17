"""Gives existing roles ``manage_live_campaigns`` (owner, 2026-12-16).

New databases get it from ``ROLE_PERMISSIONS`` when ``sync_role_groups``
creates the roles. This covers databases where the roles already exist.
Release note: Platform Admins and Media Buying Leads can now pause, resume
and end a campaign on Meta from "Campaigns on the networks" in the admin.
"""

from django.contrib.auth.management import create_permissions
from django.db import migrations

CODENAME = "manage_live_campaigns"
ROLES = ["Platform Admin", "Media Buying Lead"]


def grant(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    groups = list(Group.objects.filter(name__in=ROLES))
    if not groups:
        return  # New database: sync_role_groups seeds the roles after migrate.
    # Permissions are normally created after migrate (post_migrate).
    app_config = apps.get_app_config("accounts")
    app_config.models_module = True
    create_permissions(app_config, apps=apps, verbosity=0)
    app_config.models_module = None
    permission = Permission.objects.get(content_type__app_label="accounts", codename=CODENAME)
    for group in groups:
        group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0012_manage_live_campaigns"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
