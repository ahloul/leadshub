"""ROADMAP Q31 (M10): the read-only developer audience is retired.

A developer now works in its own broker office (``BrokerOffice.developer``),
and the office's owner holds the new client role "Developer" (created with
the other essential roles after ``migrate``). This removes what the old
audience left behind:

- the essential role "Developer View" and any custom role of the developer
  audience (their groups; the role profiles go with them);
- the ``access_developer_view`` permission.

Their users keep their accounts but lose those roles. Staff link a
developer's office in the admin instead (release notes). Not reversible:
going back leaves the roles gone, and ``migrate`` would not recreate them.
"""

from django.db import migrations

OLD_ROLE = "Developer View"


def retire(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    Group.objects.filter(name=OLD_ROLE).delete()
    Group.objects.filter(role_profile__audience="developer").delete()
    Permission.objects.filter(content_type__app_label="accounts", codename="access_developer_view").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0010_developer_offices"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(retire, migrations.RunPython.noop),
    ]
