"""RBAC: permission checks driven by the roles and permissions tables.

Two equivalent ways to protect an endpoint:

    # 1. Decorator (written below the route decorator)
    @router.post("")
    @require_permission("assets:write")
    def create_asset(...): ...

    # 2. Dependency
    @router.post("", dependencies=[Depends(permission_dependency("assets:write"))])

Both read the permissions of the user's role (user.role.permissions), so giving a
role a new permission in the database is enough; no role name is hard-coded here.
A refused call returns 403 and writes an ACCESS_DENIED entry to the audit trail.

Caution: with the decorator, do not use "from __future__ import annotations" in the
endpoint module (FastAPI may not be able to resolve the endpoint's string annotations).
"""
import functools
import inspect
import logging
import os
from typing import Any, Callable, FrozenSet, Optional

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..models.user import User
from ..services.audit_service import record_audit_event

logger = logging.getLogger("gridguard.rbac")

ACCESS_DENIED_ACTION = "ACCESS_DENIED"

# X-Forwarded-For can be forged by any client that reaches the app directly.
# Trust it only behind a reverse proxy you control.
TRUST_PROXY_HEADERS = os.getenv("AUDIT_TRUST_PROXY_HEADERS", "false").lower() == "true"


def client_ip(request: Optional[Request]) -> Optional[str]:
    if request is None:
        return None
    if TRUST_PROXY_HEADERS:
        forwarded = request.headers.get("x-forwarded-for", "")
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1][:64]  # the entry added by our own proxy
    if request.client is not None and request.client.host:
        return str(request.client.host)[:64]
    return None


def log_access_denied(
    db: Session,
    user: Optional[User],
    request: Optional[Request],
    reason: str,
    *,
    asset_id: Optional[int] = None,
    substation_id: Optional[int] = None,
    work_order_id: Optional[int] = None,
) -> None:
    """Write a rejected attempt to the security audit trail. Never raises."""
    where = ""
    if request is not None:
        where = "%s %s - " % (request.method, request.url.path)
    try:
        record_audit_event(
            db,
            user_id=getattr(user, "id", None),
            action_type=ACCESS_DENIED_ACTION,
            asset_id=asset_id,
            substation_id=substation_id,
            work_order_id=work_order_id,
            ip_address=client_ip(request),
            details=where + reason,
        )
    except Exception:
        # A failing audit write must not turn a 403 into a 500.
        logger.exception("rbac: could not write the access-denied audit entry")


def get_permission_names(user: User) -> FrozenSet[str]:
    role = getattr(user, "role", None)
    permissions = getattr(role, "permissions", None) or []
    return frozenset(p.name for p in permissions)


def has_permission(user: User, permission_key: str) -> bool:
    if not getattr(user, "is_active", False):
        return False
    return permission_key in get_permission_names(user)


def _authorize(
    user: User, request: Request, db: Session, permission_key: str
) -> User:
    if has_permission(user, permission_key):
        return user
    role_name = getattr(getattr(user, "role", None), "name", None)
    log_access_denied(
        db,
        user,
        request,
        "RBAC: role '%s' lacks permission '%s'" % (role_name, permission_key),
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access forbidden: this action requires the '%s' permission."
        % permission_key,
    )


def permission_dependency(permission_key: str) -> Callable[..., User]:
    """FastAPI dependency form. Returns the authorized user."""

    def checker(
        request: Request,
        db: Session = Depends(get_db),
        current_user: User = Depends(get_current_user),
    ) -> User:
        return _authorize(current_user, request, db, permission_key)

    return checker


def require_permission(permission_key: str) -> Callable[[Callable], Callable]:
    """Decorator form: @require_permission("assets:write")."""

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        original = inspect.signature(func)
        extra = [
            inspect.Parameter(
                "rbac_request", inspect.Parameter.KEYWORD_ONLY, annotation=Request
            ),
            inspect.Parameter(
                "rbac_db",
                inspect.Parameter.KEYWORD_ONLY,
                annotation=Session,
                default=Depends(get_db),
            ),
            inspect.Parameter(
                "rbac_user",
                inspect.Parameter.KEYWORD_ONLY,
                annotation=User,
                default=Depends(get_current_user),
            ),
        ]
        params = list(original.parameters.values())
        var_kw = [p for p in params if p.kind is inspect.Parameter.VAR_KEYWORD]
        others = [p for p in params if p.kind is not inspect.Parameter.VAR_KEYWORD]
        new_signature = original.replace(parameters=others + extra + var_kw)

        def check(kwargs: dict) -> None:
            request = kwargs.pop("rbac_request")
            db = kwargs.pop("rbac_db")
            user = kwargs.pop("rbac_user")
            _authorize(user, request, db, permission_key)

        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def wrapper(*args: Any, **kwargs: Any) -> Any:
                check(kwargs)
                return await func(*args, **kwargs)

        else:

            @functools.wraps(func)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                check(kwargs)
                return func(*args, **kwargs)

        wrapper.__signature__ = new_signature  # FastAPI injects the extra parameters
        wrapper.required_permission = permission_key
        return wrapper

    return decorator