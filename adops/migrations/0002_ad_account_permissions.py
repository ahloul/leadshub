"""Who sees and manages the platform's ad accounts (SRS §2.2, §4.2; ROADMAP M9).

``accounts.roles`` gives these to new databases (``sync_role_groups`` after
migrate). This grants them where the roles already exist; their other
permissions are left as they are:

- Ad accounts, Business Managers and relaunches in the admin, read only:
  Platform Admin and Media Buyer (and so the Media Buying Lead).
- Adding and editing ad accounts and Business Managers, and their health
  history: Platform Admin and Media Buying Lead, who manage master data.

Django creates new permissions only after migrate finishes, so this creates
them first.
"""

from django.db import migrations

VIEW = [("adops", "view_adaccount"), ("adops", "view_businessmanager"), ("campaigns", "view_relaunch")]
CHANGE = [
    ("adops", "add_adaccount"),
    ("adops", "change_adaccount"),
    ("adops", "add_businessmanager"),
    ("adops", "change_businessmanager"),
    ("adops", "view_healthchange"),
]

GRANTS = {
    "Platform Admin": VIEW + CHANGE,
    "Media Buyer": VIEW,
    "Media Buying Lead": CHANGE,
}


def _create_permissions(apps):
    from django.contrib.auth.management import create_permissions

    for label in ("adops", "campaigns"):
        app_config = apps.get_app_config(label)
        # A migration's app configs have no models module, and
        # create_permissions skips such apps; put back whatever was there.
        original = getattr(app_config, "models_module", None)
        app_config.models_module = original or True
        try:
            create_permissions(app_config, apps=apps, verbosity=0)
        finally:
            app_config.models_module = original


def _permissions(apps, names):
    from django.db.models import Q

    Permission = apps.get_model("auth", "Permission")
    query = Q(pk__in=[])
    for app_label, codename in names:
        query |= Q(content_type__app_label=app_label, codename=codename)
    return Permission.objects.filter(query)


def grant(apps, schema_editor):
    _create_permissions(apps)
    Group = apps.get_model("auth", "Group")
    for role, names in GRANTS.items():
        group = Group.objects.filter(name=role).first()
        # On a new database the roles are created after migrate, with these.
        if group is not None:
            group.permissions.add(*_permissions(apps, names))


def revoke(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, names in GRANTS.items():
        group = Group.objects.filter(name=role).first()
        if group is not None:
            group.permissions.remove(*_permissions(apps, names))


class Migration(migrations.Migration):

    dependencies = [
        ("adops", "0001_initial"),
        ("campaigns", "0010_relaunches"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.RunPython(grant, revoke),
    ]
