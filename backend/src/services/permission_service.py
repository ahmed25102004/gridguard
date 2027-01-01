"""Granular RBAC Permission Service & Role Management business logic.

Provides:
- Canonical permission catalog covering substation multi-tenancy, asset mutations,
  work order lifecycle execution, RBAC management, audit logs, and cybersecurity dashboard.
- Immediate DB-backed permission resolution for middleware enforcement (no stale JWT claims).
- Custom role creation with strict catalog validation.
- Safe user role & substation assignment with last-active-Admin self-demotion protection.
"""
from __future__ import annotations

from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models.role import Permission, Role
from ..models.substation import Substation
from ..models.user import User

ADMIN_ROLE_NAMES: FrozenSet[str] = frozenset({"Admin", "SuperAdmin"})
SYSTEM_ROLE_NAMES: FrozenSet[str] = frozenset(
    {"Admin", "SuperAdmin", "Engineer", "Technician"}
)

# Canonical platform permissions — single source of truth across seed scripts,
# middleware authorization rules, and the Role Management REST API.
CANONICAL_PERMISSIONS: Dict[str, str] = {
    "users:manage": "Create, update, and manage system user accounts and role assignments",
    "roles:manage": "View and create RBAC roles and permission mappings",
    "substations:read": "View electrical substation details and telemetry",
    "substations:write": "Register and update electrical substations",
    "assets:read": "View electrical grid assets and specifications",
    "assets:write": "Create and update electrical grid assets",
    "assets:status": "Change operational status of electrical grid assets",
    "assets:delete": "Delete electrical grid assets",
    "work_orders:read": "View maintenance work orders",
    "work_orders:write": "Create, assign, cancel, and verify maintenance work orders",
    "work_orders:execute": "Execute assigned field work orders (Assigned -> In Progress -> Completed)",
    "grid:control": "Execute critical breaker trip and switch operations",
    "alerts:view": "Monitor cybersecurity and electrical anomaly alerts",
    "audit:read": "Access immutable security and system operation audit logs",
    "security:read": "View centralized cybersecurity posture and vulnerability findings",
    "security:write": "Record vulnerability retests, update statuses, and manage scanner baselines",
}

ALL_PERMISSION_KEYS: FrozenSet[str] = frozenset(CANONICAL_PERMISSIONS.keys())

DEFAULT_ROLE_PERMISSIONS: Dict[str, Tuple[str, ...]] = {
    "SuperAdmin": tuple(CANONICAL_PERMISSIONS.keys()),
    "Admin": tuple(CANONICAL_PERMISSIONS.keys()),
    "Engineer": (
        "substations:read",
        "substations:write",
        "assets:read",
        "assets:write",
        "assets:status",
        "work_orders:read",
        "work_orders:write",
        "work_orders:execute",
        "grid:control",
        "alerts:view",
        "security:read",
    ),
    "Operator": (
        "substations:read",
        "substations:write",
        "assets:read",
        "assets:write",
        "assets:status",
        "work_orders:read",
        "work_orders:write",
        "work_orders:execute",
        "grid:control",
        "alerts:view",
        "security:read",
    ),
    "Technician": (
        "substations:read",
        "assets:read",
        "work_orders:read",
        "work_orders:execute",
        "alerts:view",
    ),
    "Viewer": (
        "substations:read",
        "assets:read",
        "work_orders:read",
        "alerts:view",
    ),
}

# Sentinel permission distinguishing databases seeded with Sprint 8 granular permissions
# from minimal legacy test fixtures that only create bare Role(name="Engineer") rows.
_GRANULAR_SENTINEL_PERMISSION = "roles:manage"


class PermissionService:
    """Centralized RBAC permission & role management service."""

    @staticmethod
    def ensure_default_permissions(db: Session) -> Dict[str, Permission]:
        """Idempotently seed canonical permissions and baseline role-permission links."""
        existing_perms = {
            p.name: p
            for p in db.query(Permission)
            .execution_options(skip_tenant_scope=True)
            .all()
        }

        created_any = False
        for name, description in CANONICAL_PERMISSIONS.items():
            if name not in existing_perms:
                perm = Permission(name=name, description=description)
                db.add(perm)
                existing_perms[name] = perm
                created_any = True

        if created_any:
            db.flush()

        # Ensure baseline system roles exist and carry their baseline granular permissions
        # without stripping any custom permissions added later by an Admin.
        existing_roles = {
            r.name: r
            for r in db.query(Role)
            .execution_options(skip_tenant_scope=True)
            .all()
        }
        for role_name in ("Admin", "Engineer", "Technician"):
            role = existing_roles.get(role_name)
            if role is None:
                role = Role(
                    name=role_name,
                    description=f"Default {role_name} role",
                )
                db.add(role)
                db.flush()
                existing_roles[role_name] = role

            current_names = {p.name for p in (role.permissions or [])}
            for req_perm in DEFAULT_ROLE_PERMISSIONS[role_name]:
                if req_perm not in current_names and req_perm in existing_perms:
                    role.permissions.append(existing_perms[req_perm])
                    current_names.add(req_perm)

        db.commit()
        return existing_perms

    @staticmethod
    def get_effective_permissions(db: Session, user: Optional[User]) -> FrozenSet[str]:
        """
        Resolve effective permission keys for a user directly from the database.

        - Inactive users or users without a role always receive an empty set.
        - Once granular permissions exist in the DB (or for any custom role),
          returns strictly the permissions linked to `user.role.permissions`.
        - For minimal legacy test fixtures where bare built-in roles exist without
          seeded Sprint 8 permissions, falls back to `DEFAULT_ROLE_PERMISSIONS`.
        """
        if user is None or not getattr(user, "is_active", False):
            return frozenset()

        role = getattr(user, "role", None)
        if role is None:
            return frozenset()

        explicit = frozenset(p.name for p in (getattr(role, "permissions", None) or []))

        # Custom roles are ALWAYS strictly DB-driven.
        if role.name not in DEFAULT_ROLE_PERMISSIONS:
            return explicit

        # Check whether Sprint 8 granular permissions have been seeded into this DB.
        has_granular_catalog = (
            db.query(Permission.id)
            .filter(Permission.name == _GRANULAR_SENTINEL_PERMISSION)
            .execution_options(skip_tenant_scope=True)
            .first()
            is not None
        )
        if has_granular_catalog:
            return explicit

        # Legacy minimal fixture fallback (built-in role created without permission rows).
        if not explicit:
            return frozenset(DEFAULT_ROLE_PERMISSIONS[role.name])

        # Legacy partial seed (only original 6 permissions): merge built-in defaults.
        return explicit | frozenset(DEFAULT_ROLE_PERMISSIONS[role.name])

    @staticmethod
    def user_has_any_permission(
        db: Session,
        user: Optional[User],
        required_permissions: Sequence[str],
    ) -> bool:
        if not required_permissions:
            return True
        effective = PermissionService.get_effective_permissions(db, user)
        return any(perm in effective for perm in required_permissions)

    @staticmethod
    def user_has_all_permissions(
        db: Session,
        user: Optional[User],
        required_permissions: Sequence[str],
    ) -> bool:
        if not required_permissions:
            return True
        effective = PermissionService.get_effective_permissions(db, user)
        return all(perm in effective for perm in required_permissions)

    @staticmethod
    def is_global_admin(user: Optional[User]) -> bool:
        if user is None or not getattr(user, "is_active", False):
            return False
        role_name = getattr(getattr(user, "role", None), "name", None)
        return role_name in ADMIN_ROLE_NAMES

    @staticmethod
    def list_catalog_permissions(db: Session) -> List[Dict[str, Any]]:
        """Return all persisted permissions supplemented by canonical definitions."""
        rows = (
            db.query(Permission)
            .order_by(Permission.name.asc())
            .execution_options(skip_tenant_scope=True)
            .all()
        )
        by_name = {
            r.name: {"id": r.id, "name": r.name, "description": r.description}
            for r in rows
        }
        for name, desc in CANONICAL_PERMISSIONS.items():
            if name not in by_name:
                by_name[name] = {"id": None, "name": name, "description": desc}
        return [by_name[k] for k in sorted(by_name.keys())]

    @staticmethod
    def list_roles(db: Session) -> List[Dict[str, Any]]:
        """Return all RBAC roles with their permission keys and assigned user counts."""
        roles = (
            db.query(Role)
            .order_by(Role.id.asc())
            .execution_options(skip_tenant_scope=True)
            .all()
        )
        counts = dict(
            db.query(User.role_id, func.count(User.id))
            .group_by(User.role_id)
            .execution_options(skip_tenant_scope=True)
            .all()
        )
        result: List[Dict[str, Any]] = []
        for role in roles:
            result.append(
                {
                    "id": role.id,
                    "name": role.name,
                    "description": role.description,
                    "permissions": sorted(p.name for p in (role.permissions or [])),
                    "user_count": int(counts.get(role.id, 0)),
                    "is_system_role": role.name in SYSTEM_ROLE_NAMES,
                    "created_at": role.created_at,
                }
            )
        return result

    @staticmethod
    def create_role(
        db: Session,
        *,
        name: str,
        description: Optional[str],
        permission_names: List[str],
    ) -> Dict[str, Any]:
        """Create a new custom RBAC role with strictly validated canonical permissions."""
        clean_name = name.strip()
        if len(clean_name) < 2:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Role name must be at least 2 characters.",
            )

        existing = (
            db.query(Role)
            .filter(func.lower(Role.name) == clean_name.lower())
            .execution_options(skip_tenant_scope=True)
            .first()
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Role '{clean_name}' already exists.",
            )

        # Ensure canonical permissions exist in DB before resolving
        persisted_perms = {
            p.name: p
            for p in db.query(Permission)
            .execution_options(skip_tenant_scope=True)
            .all()
        }
        allowed_keys = ALL_PERMISSION_KEYS | set(persisted_perms.keys())

        normalized_requested = []
        seen = set()
        for raw_key in permission_names:
            key = raw_key.strip()
            if not key or key in seen:
                continue
            if key not in allowed_keys:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Unknown permission '{key}'. "
                        f"Allowed permissions: {sorted(allowed_keys)}"
                    ),
                )
            seen.add(key)
            normalized_requested.append(key)

        perm_objects: List[Permission] = []
        for key in normalized_requested:
            perm = persisted_perms.get(key)
            if perm is None:
                perm = Permission(
                    name=key,
                    description=CANONICAL_PERMISSIONS.get(key, f"Permission {key}"),
                )
                db.add(perm)
                db.flush()
                persisted_perms[key] = perm
            perm_objects.append(perm)

        role = Role(
            name=clean_name,
            description=description.strip() if description else None,
            permissions=perm_objects,
        )
        db.add(role)
        db.commit()
        db.refresh(role)

        return {
            "id": role.id,
            "name": role.name,
            "description": role.description,
            "permissions": sorted(p.name for p in role.permissions),
            "user_count": 0,
            "is_system_role": role.name in SYSTEM_ROLE_NAMES,
            "created_at": role.created_at,
        }

    @staticmethod
    def assign_user_role(
        db: Session,
        *,
        target_user_id: int,
        actor: User,
        role_id: Optional[int] = None,
        role_name: Optional[str] = None,
        substation_id: Optional[int] = None,
        update_substation: bool = False,
    ) -> Tuple[User, Dict[str, Any], Dict[str, Any]]:
        """
        Reassign a user's RBAC role (and optionally substation scope).

        Protects against last-active-Admin demotion so the platform can never be
        locked out of administrative access.
        """
        target = (
            db.query(User)
            .filter(User.id == target_user_id)
            .execution_options(skip_tenant_scope=True)
            .first()
        )
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User with ID {target_user_id} not found.",
            )

        new_role: Optional[Role] = None
        if role_id is not None:
            new_role = (
                db.query(Role)
                .filter(Role.id == role_id)
                .execution_options(skip_tenant_scope=True)
                .first()
            )
        elif role_name:
            new_role = (
                db.query(Role)
                .filter(func.lower(Role.name) == role_name.strip().lower())
                .execution_options(skip_tenant_scope=True)
                .first()
            )

        if new_role is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Target role does not exist.",
            )

        current_role_name = getattr(target.role, "name", None)
        if (
            current_role_name in ADMIN_ROLE_NAMES
            and new_role.name not in ADMIN_ROLE_NAMES
            and target.is_active
        ):
            active_admin_count = (
                db.query(func.count(User.id))
                .join(Role, User.role_id == Role.id)
                .filter(
                    User.is_active.is_(True),
                    Role.name.in_(tuple(ADMIN_ROLE_NAMES)),
                )
                .execution_options(skip_tenant_scope=True)
                .scalar()
                or 0
            )
            if active_admin_count <= 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "Cannot demote the last active Administrator. "
                        "Assign another active Admin before changing this role."
                    ),
                )

        should_update_substation = update_substation or substation_id is not None
        if should_update_substation and substation_id is not None:
            sub = (
                db.query(Substation)
                .filter(Substation.id == substation_id)
                .execution_options(skip_tenant_scope=True)
                .first()
            )
            if sub is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Substation with ID {substation_id} not found.",
                )

        before_snapshot = {
            "user_id": target.id,
            "email": target.email,
            "role_id": target.role_id,
            "role": current_role_name,
            "substation_id": target.substation_id,
            "actor_id": actor.id,
        }

        target.role_id = new_role.id
        if should_update_substation:
            target.substation_id = substation_id

        db.commit()
        db.refresh(target)

        after_snapshot = {
            "user_id": target.id,
            "email": target.email,
            "role_id": target.role_id,
            "role": new_role.name,
            "substation_id": target.substation_id,
            "actor_id": actor.id,
        }
        return target, before_snapshot, after_snapshot
