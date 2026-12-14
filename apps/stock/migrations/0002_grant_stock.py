"""Give every existing firm's seeded roles the F4 grants.

A firm created from here on gets them from the catalogue's seeds; this does the
same for firms that already exist, on roles that still carry their seed key.
The owner holds everything without a grant. Idempotent.
"""

from django.db import migrations

# Frozen here: resource -> seed key -> (read, write, delete, receive).
GRANTS = {
    "stock": {
        "admin": (True, True, False, False),
        "operations": (True, True, False, False),
        "technician": (True, False, False, False),
        "accountant": (True, True, False, False),
    },
    "part_usage": {
        "admin": (True, True, True, False),
        "operations": (True, True, True, False),
        "technician": (True, True, True, False),
        "accountant": (True, False, False, False),
    },
    "notify_stock": {
        "admin": (False, False, False, True),
        "operations": (False, False, False, True),
    },
}


def grant(apps, schema_editor):
    role_model = apps.get_model("users", "CompanyRole")
    grant_model = apps.get_model("users", "RoleGrant")
    keys = {key for seeds in GRANTS.values() for key in seeds}
    roles = list(role_model._base_manager.filter(system_key__in=keys, is_deleted=False))
    grant_model.objects.bulk_create(
        [
            grant_model(
                role=role,
                resource=resource,
                can_read=seeds[role.system_key][0],
                can_write=seeds[role.system_key][1],
                can_delete=seeds[role.system_key][2],
                can_receive=seeds[role.system_key][3],
            )
            for resource, seeds in GRANTS.items()
            for role in roles
            if role.system_key in seeds
        ],
        ignore_conflicts=True,
    )


def revoke(apps, schema_editor):
    apps.get_model("users", "RoleGrant").objects.filter(resource__in=list(GRANTS)).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("stock", "0001_initial"),
        ("users", "0009_drop_user_role_column"),
    ]

    operations = [migrations.RunPython(grant, revoke)]
