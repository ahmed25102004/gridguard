"""
GridGuard Production Pre-Handover Hardening Script.

Prepares the live Hostinger VPS database and environment before onboarding
real power station data:
  1. Audits environment variables for default/weak secrets.
  2. Deactivates or deletes all seeded demo accounts (`*.@gridguard.ai`).
  3. Optionally creates the real Station Administrator account.

Usage:
  python -m backend.scripts.prepare_station_production --check-env
  python -m backend.scripts.prepare_station_production --purge-demo --admin-email ops@station.gov.eg --admin-password "..."
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path
from typing import List

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend.src.database import SessionLocal  # noqa: E402
from backend.src.helpers.auth import hash_password  # noqa: E402
from backend.src.helpers.password_policy import validate_password_strength  # noqa: E402
from backend.src.models import Role, User  # noqa: E402

DEMO_EMAILS = (
    "operator@gridguard.ai",
    "ai-engineer@gridguard.ai",
    "appsec@gridguard.ai",
    "technician@gridguard.ai",
)

WEAK_SECRET_MARKERS = (
    "CHANGE_ME",
    "gridguard-esp32-dev-key-2026",
    "gridguard_minio_secret",
    "dev-secret",
    "changeme",
    "password123",
)

REQUIRED_PROD_ENV_VARS = (
    "JWT_SECRET_KEY",
    "POSTGRES_PASSWORD",
    "REDIS_PASSWORD",
    "MINIO_ROOT_PASSWORD",
    "GRIDGUARD_DEVICE_KEY",
)


def audit_production_env() -> List[str]:
    """Returns a list of secret hygiene violations found in os.environ."""
    issues: List[str] = []
    for var in REQUIRED_PROD_ENV_VARS:
        val = (os.getenv(var) or "").strip()
        if not val:
            issues.append(f"MISSING: {var} is not set.")
            continue
        if len(val) < 16:
            issues.append(f"WEAK: {var} must be at least 16 characters.")
        for marker in WEAK_SECRET_MARKERS:
            if marker.lower() in val.lower():
                issues.append(f"DEFAULT_SECRET: {var} contains placeholder/default marker '{marker}'.")
                break
    return issues


def purge_or_disable_demo_users(delete_records: bool = False) -> int:
    """Removes or deactivates all seeded demo accounts from the database."""
    db = SessionLocal()
    affected = 0
    try:
        for email in DEMO_EMAILS:
            user = db.query(User).filter(User.email == email).first()
            if not user:
                continue
            if delete_records:
                db.delete(user)
            else:
                user.is_active = False
                user.hashed_password = hash_password(secrets.token_urlsafe(32) + "!Aa1")
            affected += 1
        db.commit()
        return affected
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def create_station_admin(email: str, password: str, full_name: str) -> User:
    """Creates (or updates) a production Station Admin user."""
    validate_password_strength(password)
    db = SessionLocal()
    try:
        admin_role = db.query(Role).filter(Role.name == "Admin").first()
        if not admin_role:
            admin_role = Role(name="Admin", description="Station Platform Administrator")
            db.add(admin_role)
            db.flush()

        existing = db.query(User).filter(User.email == email).first()
        if existing:
            existing.hashed_password = hash_password(password)
            existing.full_name = full_name
            existing.role_id = admin_role.id
            existing.is_active = True
            db.commit()
            db.refresh(existing)
            return existing

        user = User(
            email=email,
            hashed_password=hash_password(password),
            full_name=full_name,
            role_id=admin_role.id,
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare GridGuard for real power station handover.")
    parser.add_argument("--check-env", action="store_true", help="Audit environment variables for weak/default secrets.")
    parser.add_argument("--purge-demo", action="store_true", help="Disable all demo users and randomize their passwords.")
    parser.add_argument("--delete-demo", action="store_true", help="Hard-delete demo users instead of disabling them.")
    parser.add_argument("--admin-email", type=str, help="Real station administrator email to provision.")
    parser.add_argument("--admin-password", type=str, help="Strong password for the station administrator.")
    parser.add_argument("--admin-name", type=str, default="Station Operations Admin", help="Admin full name.")
    args = parser.parse_args()

    exit_code = 0
    if args.check_env:
        issues = audit_production_env()
        if issues:
            print("[FAIL] Production secret audit found issues:")
            for issue in issues:
                print(f"  - {issue}")
            exit_code = 1
        else:
            print("[OK] All required production secrets passed length and placeholder checks.")

    if args.purge_demo or args.delete_demo:
        count = purge_or_disable_demo_users(delete_records=args.delete_demo)
        mode = "deleted" if args.delete_demo else "disabled + password-rotated"
        print(f"[OK] Demo accounts {mode}: {count}")

    if args.admin_email:
        if not args.admin_password:
            print("[ERROR] --admin-password is required when using --admin-email.")
            return 2
        user = create_station_admin(args.admin_email, args.admin_password, args.admin_name)
        print(f"[OK] Provisioned production Station Admin: {user.email} (id={user.id})")

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
