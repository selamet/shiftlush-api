"""Give every existing firm's seeded roles the F3 `document_link` grants.

A firm created from here on gets them from the catalogue's seeds; this does the
same for firms that already exist, on roles that still carry their seed key.
The owner holds everything without a grant. Idempotent.
"""

from django.db import migrations

RESOURCE = "document_link"
# Frozen here: seed key -> (read, write, delete).
GRANTS = {
    "admin": (True, True, False),
    "operations": (True, True, False),
    "technician": (True, True, False),
    "accountant": (True, False, False),
}


def grant(apps, schema_editor):
    role_model = apps.get_model("users", "CompanyRole")
    grant_model = apps.get_model("users", "RoleGrant")
    roles = role_model._base_manager.filter(system_key__in=GRANTS, is_deleted=False)
    grant_model.objects.bulk_create(
        [
            grant_model(
                role=role,
                resource=RESOURCE,
                can_read=GRANTS[role.system_key][0],
                can_write=GRANTS[role.system_key][1],
                can_delete=GRANTS[role.system_key][2],
            )
            for role in roles
        ],
        ignore_conflicts=True,
    )


def revoke(apps, schema_editor):
    apps.get_model("users", "RoleGrant").objects.filter(resource=RESOURCE).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("sharing", "0001_initial"),
        ("users", "0009_drop_user_role_column"),
    ]

    operations = [migrations.RunPython(grant, revoke)]
