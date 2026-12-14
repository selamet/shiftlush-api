"""Give every existing firm's seeded roles the F1 grants.

`field_collection` (money taken in the field) and `ledger_handover` (the
office taking a technician's cash) were added to the catalogue with F1. A firm
created since gets them from the seeds; this does the same for the firms that
already existed, on the roles that still carry their seed key. The owner holds
everything without a grant. Idempotent: an existing grant is left alone.
"""

from django.db import migrations

# Frozen here, like the models: resource -> seed key -> (read, write, delete).
GRANTS = {
    "field_collection": {
        "admin": (True, True, False),
        "operations": (True, True, False),
        "technician": (True, True, False),
        "accountant": (True, False, False),
    },
    "ledger_handover": {
        "admin": (False, True, False),
        "accountant": (False, True, False),
    },
}


def grant(apps, schema_editor):
    role_model = apps.get_model("users", "CompanyRole")
    grant_model = apps.get_model("users", "RoleGrant")
    rows = []
    for resource, by_role in GRANTS.items():
        # The base manager: unscoped, whether this runs as a migration or from a test.
        for role in role_model._base_manager.filter(system_key__in=by_role, is_deleted=False):
            read, write, delete = by_role[role.system_key]
            rows.append(
                grant_model(
                    role=role,
                    resource=resource,
                    can_read=read,
                    can_write=write,
                    can_delete=delete,
                )
            )
    grant_model.objects.bulk_create(rows, ignore_conflicts=True)


def revoke(apps, schema_editor):
    apps.get_model("users", "RoleGrant").objects.filter(resource__in=GRANTS).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("ledger", "0009_field_collection"),
        ("users", "0009_drop_user_role_column"),
    ]

    operations = [migrations.RunPython(grant, revoke)]
