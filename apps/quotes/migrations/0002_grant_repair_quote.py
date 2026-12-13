"""Give every existing firm's seeded roles the new `repair_quote` grants.

A firm created from here on gets them from the catalogue's seeds when its roles
are made. This does the same for the firms that already exist, on the roles
that still carry their seed key; a role a firm made itself gets nothing, as it
would for any new resource. Idempotent: an existing grant is left alone.
"""

from django.db import migrations

RESOURCE = "repair_quote"
# Frozen here, like the models, so a later change to the catalogue's seeds does
# not change what this migration did.
GRANTS = {
    "admin": (True, True, True),
    "operations": (True, True, True),
    "accountant": (True, False, False),
}


def grant(apps, schema_editor):
    role_model = apps.get_model("users", "CompanyRole")
    grant_model = apps.get_model("users", "RoleGrant")
    roles = role_model.objects.filter(system_key__in=GRANTS, is_deleted=False)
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
        ("quotes", "0001_initial"),
        ("users", "0009_drop_user_role_column"),
    ]

    operations = [migrations.RunPython(grant, revoke)]
