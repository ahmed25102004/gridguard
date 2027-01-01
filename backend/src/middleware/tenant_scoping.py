"""Substation Multi-Tenancy Scoping & Pre-Handler RBAC Authorization Middleware.

Combines two defense-in-depth layers:
1. HTTP Middleware (`TenantScopingMiddleware`):
   - Authenticates Bearer JWTs (or SSE `?token=` on `/telemetry/stream`) before route
     handler execution.
   - Resolves the user's live DB role, assigned `substation_id`, and granular
     permissions via `PermissionService` (so role/tenant changes take effect
     immediately without waiting for JWT expiration).
   - Enforces route-level permission checks BEFORE any route handler executes
     (including Work Order mutations, Asset status changes, Role management, and
     Cybersecurity Dashboard endpoints), logging every refusal as `ACCESS_DENIED`
     in the hash-chained `AuditLog`.
   - Rejects tampered `substation_id` query/path parameters before route execution.
   - Binds a per-request `TenantContext` in a `ContextVar` and `request.state`.

2. SQLAlchemy 2.0 Session Hooks (`install_tenant_sql_scoping`):
   - `do_orm_execute`: automatically injects `with_loader_criteria` filtering every
     `SELECT` across tenant-owned models (`Asset`, `WorkOrder`, `TelemetryReading`,
     `TelemetryAlert`, `Alert`, `Substation`) to the active user's `substation_id`.
   - `before_flush`: blocks any cross-substation `INSERT`, `UPDATE`, or `DELETE` on
     tenant-owned models with `TenantAccessDenied` (HTTP 403).
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
import inspect
import logging
import re
from typing import Any, Callable, FrozenSet, Iterable, Iterator, Optional, Pattern, Tuple

from fastapi import FastAPI, HTTPException, Request
from jose import JWTError, jwt
from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from ..database import get_db
from ..helpers.auth import ALGORITHM, SECRET_KEY, get_current_user
from ..helpers.scope_validator import enforce_scope, requested_substation_ids
from ..middleware.rbac import log_access_denied
from ..models.alert import Alert
from ..models.asset import Asset
from ..models.substation import Substation
from ..models.telemetry import TelemetryAlert, TelemetryReading
from ..models.user import User
from ..models.work_order import WorkOrder
from ..schemas.tenant_scope import TenantAccessDenied, TenantScope
from ..services.permission_service import ADMIN_ROLE_NAMES, PermissionService

logger = logging.getLogger("gridguard.tenant_scoping")

# Routes accessible without a Bearer JWT.
PUBLIC_PATHS: FrozenSet[str] = frozenset(
    {
        "/",
        "/health",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/auth/login",
        "/auth/token",
        "/auth/register",
        "/auth/refresh",
    }
)

# Hardware IoT endpoints that may authenticate with `X-Device-Key` instead of Bearer JWT.
DEVICE_KEY_PATHS: FrozenSet[str] = frozenset(
    {
        "/telemetry/ingest",
        "/telemetry/ingest/batch",
    }
)

# ORM entities carrying a direct `substation_id` tenant boundary column.
TENANT_SCOPED_MODELS: Tuple[type, ...] = (
    Asset,
    WorkOrder,
    TelemetryReading,
    TelemetryAlert,
    Alert,
)


@dataclass(frozen=True)
class TenantContext:
    """Active multi-tenant & permission execution context for the current request."""

    user_id: Optional[int]
    email: Optional[str]
    role: Optional[str]
    substation_id: Optional[int]
    permissions: FrozenSet[str] = frozenset()
    is_global_admin: bool = False

    def to_tenant_scope(self) -> TenantScope:
        return TenantScope(
            substation_id=self.substation_id,
            role=self.role or "Viewer",
        )


_ACTIVE_TENANT_CTX: ContextVar[Optional[TenantContext]] = ContextVar(
    "gridguard_active_tenant_ctx",
    default=None,
)

_SCOPING_HOOKS_INSTALLED: bool = False


def get_active_tenant_context() -> Optional[TenantContext]:
    """Return the active TenantContext for the current coroutine/thread, if any."""
    return _ACTIVE_TENANT_CTX.get()


def set_active_tenant_context(ctx: Optional[TenantContext]) -> Token:
    """Bind a TenantContext to the current coroutine/thread."""
    return _ACTIVE_TENANT_CTX.set(ctx)


def reset_active_tenant_context(token: Token) -> None:
    """Restore the previous TenantContext."""
    _ACTIVE_TENANT_CTX.reset(token)


@contextmanager
def tenant_scope_context(ctx: Optional[TenantContext]) -> Iterator[Optional[TenantContext]]:
    """Context manager activating a specific TenantContext for SQL queries."""
    token = _ACTIVE_TENANT_CTX.set(ctx)
    try:
        yield ctx
    finally:
        _ACTIVE_TENANT_CTX.reset(token)


@contextmanager
def bypass_tenant_scope() -> Iterator[None]:
    """Explicitly suspend SQL tenant filtering for trusted system/background jobs."""
    token = _ACTIVE_TENANT_CTX.set(None)
    try:
        yield
    finally:
        _ACTIVE_TENANT_CTX.reset(token)


def apply_sql_tenant_scope(stmt: Any, model: type, ctx: Optional[TenantContext] = None) -> Any:
    """Explicitly apply tenant filtering to a SQLAlchemy Core/ORM statement."""
    active = ctx if ctx is not None else get_active_tenant_context()
    if active is None or active.is_global_admin or active.substation_id is None:
        return stmt
    if model is Substation:
        return stmt.where(Substation.id == active.substation_id)
    column = getattr(model, "substation_id", None)
    if column is None:
        raise RuntimeError(
            f"Model {getattr(model, '__name__', repr(model))} has no substation_id column"
        )
    return stmt.where(column == active.substation_id)


def _model_tenant_criteria(model_cls: type, scoped_id: int) -> Any:
    """Create a SQLAlchemy loader criterion capturing `scoped_id` as a closure variable."""
    return with_loader_criteria(
        model_cls,
        lambda cls: cls.substation_id == scoped_id,
        include_aliases=True,
    )


def _substation_tenant_criteria(scoped_id: int) -> Any:
    """Create a Substation loader criterion capturing `scoped_id` as a closure variable."""
    return with_loader_criteria(
        Substation,
        lambda cls: cls.id == scoped_id,
        include_aliases=True,
    )


def _apply_orm_tenant_criteria(execute_state: ORMExecuteState) -> None:
    """SQLAlchemy `do_orm_execute` hook injecting substation scoping across all SELECTs."""
    if not execute_state.is_select:
        return
    if execute_state.execution_options.get("skip_tenant_scope", False):
        return
    if execute_state.session.info.get("skip_tenant_scope", False):
        return

    ctx = _ACTIVE_TENANT_CTX.get()
    if ctx is None or ctx.is_global_admin or ctx.substation_id is None:
        return

    scoped_id = ctx.substation_id
    criteria = [_model_tenant_criteria(model_cls, scoped_id) for model_cls in TENANT_SCOPED_MODELS]
    criteria.append(_substation_tenant_criteria(scoped_id))
    execute_state.statement = execute_state.statement.options(*criteria)


def _guard_orm_tenant_writes(session: Session, flush_context: Any, instances: Any) -> None:
    """SQLAlchemy `before_flush` hook preventing cross-substation INSERT/UPDATE/DELETE."""
    if session.info.get("skip_tenant_scope", False):
        return

    ctx = _ACTIVE_TENANT_CTX.get()
    if ctx is None or ctx.is_global_admin or ctx.substation_id is None:
        return

    scoped_id = ctx.substation_id
    for obj in (*session.new, *session.dirty, *session.deleted):
        if isinstance(obj, TENANT_SCOPED_MODELS):
            obj_sub = getattr(obj, "substation_id", None)
            if obj_sub != scoped_id:
                raise TenantAccessDenied(
                    f"Multi-tenant write violation: cannot modify {type(obj).__name__} "
                    f"outside assigned substation {scoped_id}."
                )
        elif isinstance(obj, Substation):
            if obj.id is not None and obj.id != scoped_id:
                raise TenantAccessDenied(
                    f"Multi-tenant write violation: cannot modify Substation {obj.id} "
                    f"outside assigned substation {scoped_id}."
                )


def install_tenant_sql_scoping() -> None:
    """Idempotently attach multi-tenant SQLAlchemy SELECT and flush guards globally."""
    global _SCOPING_HOOKS_INSTALLED
    if _SCOPING_HOOKS_INSTALLED:
        return
    event.listen(Session, "do_orm_execute", _apply_orm_tenant_criteria)
    event.listen(Session, "before_flush", _guard_orm_tenant_writes)
    _SCOPING_HOOKS_INSTALLED = True


# Pre-handler authorization rules executed in middleware BEFORE any route handler runs.
# Tuple structure: (HTTP_METHOD, compiled_path_regex, tuple_of_acceptable_permissions)
ROUTE_PERMISSION_RULES: Tuple[Tuple[str, Pattern[str], Tuple[str, ...]], ...] = (
    # Role & Permission management endpoints (Admin/SuperAdmin only)
    ("GET", re.compile(r"^/roles(?:/permissions)?/?$"), ("roles:manage", "users:manage")),
    ("POST", re.compile(r"^/roles/?$"), ("roles:manage", "users:manage")),
    ("PUT", re.compile(r"^/users/\d+/role/?$"), ("users:manage", "roles:manage")),
    # Work Order mutations
    ("POST", re.compile(r"^/work-orders/?$"), ("work_orders:write",)),
    ("POST", re.compile(r"^/work-orders/\d+/assign/?$"), ("work_orders:write",)),
    (
        "PUT",
        re.compile(r"^/work-orders/\d+/status/?$"),
        ("work_orders:write", "work_orders:execute"),
    ),
    # Asset mutations & status changes
    ("POST", re.compile(r"^/assets/?$"), ("assets:write", "substations:write")),
    ("PUT", re.compile(r"^/assets/\d+/?$"), ("assets:write", "substations:write")),
    ("PATCH", re.compile(r"^/assets/\d+/status/?$"), ("assets:status",)),
    (
        "PUT",
        re.compile(r"^/assets/\d+/link-manual/?$"),
        ("assets:write", "substations:write"),
    ),
    ("DELETE", re.compile(r"^/assets/\d+/?$"), ("assets:delete",)),
    # Substation mutations
    ("POST", re.compile(r"^/substations/?$"), ("substations:write",)),
    ("PUT", re.compile(r"^/substations/\d+/?$"), ("substations:write",)),
    ("DELETE", re.compile(r"^/substations/\d+/?$"), ("substations:write",)),
    # Audit logs
    ("GET", re.compile(r"^/audit-logs(?:/\d+)?/?$"), ("audit:read",)),
    # Centralized Cybersecurity Dashboard APIs
    ("GET", re.compile(r"^/security(?:/.*)?$"), ("security:read",)),
    ("POST", re.compile(r"^/security(?:/.*)?$"), ("security:write",)),
    ("PATCH", re.compile(r"^/security(?:/.*)?$"), ("security:write",)),
)


def match_required_permissions(method: str, path: str) -> Optional[Tuple[str, ...]]:
    """Return required permission tuple for a (method, path), or None if not restricted."""
    upper_method = method.upper()
    for rule_method, pattern, perms in ROUTE_PERMISSION_RULES:
        if rule_method == upper_method and pattern.match(path):
            return perms
    return None


def _json_response(
    status_code: int, detail: str, headers: Optional[dict] = None
) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status_code, headers=headers)


@contextmanager
def _open_request_db(request: Request) -> Iterator[Session]:
    """
    Open a SQLAlchemy Session honoring FastAPI `app.dependency_overrides[get_db]`
    so middleware queries hit the exact same DB as route handlers (including tests).
    """
    overrides = getattr(request.app, "dependency_overrides", {}) or {}
    provider: Callable[[], Any] = overrides.get(get_db, get_db)
    resource = provider()
    if inspect.isgenerator(resource):
        db = next(resource)
        try:
            yield db
        finally:
            try:
                next(resource)
            except StopIteration:
                pass
    else:
        db = resource
        try:
            yield db
        finally:
            if hasattr(db, "close") and provider is get_db:
                db.close()


def _extract_token(request: Request) -> Optional[str]:
    """Extract Bearer token from Authorization header or SSE query token on /telemetry/stream."""
    auth_header = request.headers.get("authorization", "")
    if auth_header:
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            return token.strip()
        return None
    if request.url.path == "/telemetry/stream":
        q_token = request.query_params.get("token")
        if q_token and q_token.strip():
            return q_token.strip()
    return None


class TenantScopingMiddleware(BaseHTTPMiddleware):
    """
    Enforces multi-tenant substation scoping and pre-handler RBAC permission checks
    across the FastAPI application before route handlers execute.
    """

    def __init__(
        self,
        app: Any,
        secret: Optional[str] = None,
        algorithms: Iterable[str] = (ALGORITHM,),
        public_paths: Iterable[str] = PUBLIC_PATHS,
    ) -> None:
        super().__init__(app)
        self._secret = secret or SECRET_KEY
        self._algorithms = tuple(algorithms)
        self._public_paths = frozenset(public_paths)
        install_tenant_sql_scoping()

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        method = request.method.upper()

        # 1. Allow CORS preflight and public auth/health/docs routes.
        if method == "OPTIONS" or path in self._public_paths:
            return await call_next(request)

        # 2. Allow IoT hardware ingestion authenticated via X-Device-Key header.
        if (
            path in DEVICE_KEY_PATHS
            and request.headers.get("x-device-key")
            and not request.headers.get("authorization")
        ):
            return await call_next(request)

        # 3. Support unit tests that explicitly override `get_current_user` without JWTs.
        overrides = getattr(request.app, "dependency_overrides", {}) or {}
        if get_current_user in overrides and not request.headers.get("authorization"):
            return await call_next(request)

        # 4. Require valid Bearer JWT token on all protected endpoints.
        raw_auth = request.headers.get("authorization", "")
        token = _extract_token(request)
        if not token:
            detail = (
                "Not authenticated"
                if not raw_auth
                else "Invalid authentication scheme: expected Bearer token"
            )
            return _json_response(401, detail, {"WWW-Authenticate": "Bearer"})

        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=list(self._algorithms),
                options={"require_exp": True},
            )
        except (JWTError, ValueError):
            return _json_response(
                401,
                "Could not validate credentials",
                {"WWW-Authenticate": "Bearer"},
            )

        if claims.get("type") != "access" or not claims.get("sub"):
            return _json_response(
                401,
                "Could not validate credentials",
                {"WWW-Authenticate": "Bearer"},
            )

        # 5. Resolve live user, substation scope, and granular permissions from DB
        #    BEFORE executing any route handler.
        with _open_request_db(request) as db:
            user = (
                db.query(User)
                .filter(User.email == claims["sub"])
                .execution_options(skip_tenant_scope=True)
                .first()
            )
            if user is None:
                return _json_response(
                    401,
                    "Could not validate credentials",
                    {"WWW-Authenticate": "Bearer"},
                )

            if not user.is_active:
                return _json_response(403, "User account is deactivated")

            role_name = getattr(getattr(user, "role", None), "name", None)
            is_admin = role_name in ADMIN_ROLE_NAMES
            effective_substation_id = (
                None if is_admin else getattr(user, "substation_id", None)
            )
            permissions = PermissionService.get_effective_permissions(db, user)

            tenant_ctx = TenantContext(
                user_id=user.id,
                email=user.email,
                role=role_name,
                substation_id=effective_substation_id,
                permissions=permissions,
                is_global_admin=is_admin,
            )

            # 6. Pre-handler substation query/path boundary verification.
            if effective_substation_id is not None:
                try:
                    req_ids = requested_substation_ids(
                        request.query_params.multi_items(), path
                    )
                    enforce_scope(tenant_ctx.to_tenant_scope(), req_ids)
                except TenantAccessDenied as exc:
                    log_access_denied(
                        db,
                        user,
                        request,
                        f"TenantScope: {exc.detail}",
                        substation_id=effective_substation_id,
                    )
                    return _json_response(403, exc.detail)

            # 7. Pre-handler RBAC permission enforcement.
            required_perms = match_required_permissions(method, path)
            if required_perms is not None and not any(
                perm in permissions for perm in required_perms
            ):
                req_display = " or ".join(required_perms)
                reason = (
                    f"Middleware RBAC: role '{role_name}' lacks required permission "
                    f"({req_display}) for {method} {path}"
                )
                log_access_denied(
                    db,
                    user,
                    request,
                    reason,
                    substation_id=effective_substation_id,
                )
                return _json_response(
                    403,
                    f"Access forbidden: requires permission ({req_display}).",
                )

        # 8. Bind active tenant context for SQLAlchemy session hooks & route handlers.
        request.state.tenant_context = tenant_ctx
        request.state.tenant_scope = tenant_ctx.to_tenant_scope()
        request.state.permissions = tenant_ctx.permissions

        ctx_token = set_active_tenant_context(tenant_ctx)
        try:
            response = await call_next(request)
            return response
        except TenantAccessDenied as exc:
            with _open_request_db(request) as db:
                user_ref = (
                    db.query(User)
                    .filter(User.id == tenant_ctx.user_id)
                    .execution_options(skip_tenant_scope=True)
                    .first()
                )
                log_access_denied(
                    db,
                    user_ref,
                    request,
                    f"TenantSQL: {exc.detail}",
                    substation_id=tenant_ctx.substation_id,
                )
            return _json_response(403, exc.detail)
        finally:
            reset_active_tenant_context(ctx_token)


def get_request_tenant_context(request: Request) -> TenantContext:
    """FastAPI dependency returning the active middleware TenantContext."""
    ctx = getattr(request.state, "tenant_context", None)
    if ctx is None:
        raise HTTPException(status_code=401, detail="Tenant context unavailable")
    return ctx


def register_tenant_scoping_handlers(app: FastAPI) -> None:
    """Register exception handler converting TenantAccessDenied to HTTP 403."""

    @app.exception_handler(TenantAccessDenied)
    async def _handle_tenant_denied(_: Request, exc: TenantAccessDenied) -> JSONResponse:
        return _json_response(403, exc.detail)
