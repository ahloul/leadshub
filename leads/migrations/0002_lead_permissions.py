"""Who works leads, uploads batches and sees routing (SRS §2.2; ROADMAP M5, M7, Q14, Q15).

``accounts.roles`` gives these to new databases (``sync_role_groups`` after
migrate). This grants them where the roles already exist; their other
permissions are left as they are:

- ``assign_leads``: Broker Owner (Q14: the owner sees every lead and assigns them).
- ``upload_lead_batches``: Platform Admin and Media Buyer (and so the Media
  Buying Lead).
- Pools in the admin: Platform Admin and Media Buyer see them; Platform
  Admin and Media Buying Lead pause or end them.
- Leads waiting, routing draws and organic batches in the admin: Platform
  Admin and Media Buying Lead.

Django creates new permissions only after migrate finishes, so this creates
them first.
"""

from django.db import migrations

ASSIGN = [("accounts", "assign_leads")]
UPLOAD = [("accounts", "upload_lead_batches")]
POOLS_VIEW = [("campaigns", "view_campaignpool")]
POOLS_CHANGE = [("campaigns", "change_campaignpool")]
ROUTING = [("leads", "view_inboundlead"), ("leads", "view_routingdrawlog"), ("leads", "view_leadbatch")]

GRANTS = {
    "Broker Owner": ASSIGN,
    "Platform Admin": UPLOAD + POOLS_VIEW + POOLS_CHANGE + ROUTING,
    "Media Buyer": UPLOAD + POOLS_VIEW,
    "Media Buying Lead": POOLS_CHANGE + ROUTING,
}


def _create_permissions(apps):
    from django.contrib.auth.management import create_permissions

    for label in ("accounts", "campaigns", "leads"):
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
        ("leads", "0001_initial"),
        ("accounts", "0009_lead_capabilities"),
        ("campaigns", "0007_campaign_pools"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.RunPython(grant, revoke),
    ]
