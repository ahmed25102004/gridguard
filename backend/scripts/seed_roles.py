import sys
from pathlib import Path

# Add project root directory to sys.path to enable clean imports when running standalone
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT_DIR))

# noqa: E402 - imports must follow the project root path setup
from backend.src.database import Base, SessionLocal, engine  # noqa: E402
from backend.src.models import Permission, Role  # noqa: E402
from backend.src.services.permission_service import (  # noqa: E402
    CANONICAL_PERMISSIONS,
    DEFAULT_ROLE_PERMISSIONS,
)

# Definition of granular permissions for GridGuard smart grid platform
SYSTEM_PERMISSIONS = [
    {"name": name, "description": description}
    for name, description in CANONICAL_PERMISSIONS.items()
]

# Definition of initial system roles and their assigned permission mappings
SYSTEM_ROLES = [
    {
        "name": "Admin",
        "description": "System administrator with comprehensive administrative access",
        "permissions": list(DEFAULT_ROLE_PERMISSIONS["Admin"]),
    },
    {
        "name": "Engineer",
        "description": "Grid electrical engineer with operational and control access",
        "permissions": list(DEFAULT_ROLE_PERMISSIONS["Engineer"]),
    },
    {
        "name": "Technician",
        "description": "Field technician with inspection and assigned work order execution access",
        "permissions": list(DEFAULT_ROLE_PERMISSIONS["Technician"]),
    },
]


def seed_roles() -> None:
    """
    Idempotently populate database with baseline system permissions and roles.
    Safe to execute repeatedly without duplicating records or encountering conflicts.
    """
    # Guarantee tables are created in the database first
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        print("--- Starting GridGuard Role & Permission Seeding ---")

        # 1. Seed Permissions idempotently
        permission_map = {}
        for perm_info in SYSTEM_PERMISSIONS:
            existing_perm = (
                db.query(Permission)
                .filter(Permission.name == perm_info["name"])
                .first()
            )
            if not existing_perm:
                existing_perm = Permission(
                    name=perm_info["name"],
                    description=perm_info["description"],
                )
                db.add(existing_perm)
                print(f" [+] Created permission: {perm_info['name']}")
            else:
                print(f" [=] Permission already exists: {perm_info['name']}")

            permission_map[perm_info["name"]] = existing_perm

        db.commit()

        # Refresh permission instances into session
        for perm in permission_map.values():
            db.refresh(perm)

        # 2. Seed Roles and link their assigned permissions idempotently
        for role_info in SYSTEM_ROLES:
            role = db.query(Role).filter(Role.name == role_info["name"]).first()
            if not role:
                role = Role(
                    name=role_info["name"],
                    description=role_info["description"],
                )
                db.add(role)
                print(f" [+] Created role: {role_info['name']}")
            else:
                print(f" [=] Role already exists: {role_info['name']}")

            # Associate designated permissions with the role
            assigned_perms = [
                permission_map[p_name]
                for p_name in role_info["permissions"]
                if p_name in permission_map
            ]
            role.permissions = assigned_perms

        db.commit()
        print("--- Seeding Completed Successfully ---")

    except Exception as error:
        db.rollback()
        print(f"[!] Seeding failed: {error}")
        raise error
    finally:
        db.close()


if __name__ == "__main__":
    seed_roles()
