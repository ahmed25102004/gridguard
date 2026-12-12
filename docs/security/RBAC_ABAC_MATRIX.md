# RBAC and ABAC Permission Matrix

Sprint 5, Lane 6 (AppSec & API Security)
Reference: OWASP API Security Top 10 2023, API1 (BOLA/IDOR) and API5 (Broken Function Level Authorization)

## 1. Purpose

Map every API endpoint to the permission it needs (RBAC) and the object-level rule
that applies (ABAC), explain how IDOR is defended, and list the gaps found.
This document comes from reading the routers and services. The "Basis" column
says how each row was checked: `code` means the route function was read in full,
`scan` means only its dependency and role lines were read.

## 2. Deliverables

| File | Role |
|---|---|
| `backend/src/middleware/rbac.py` | `@require_permission(key)` decorator and `permission_dependency(key)` |
| `backend/src/helpers/object_authorization.py` | `authorize_asset`, `authorize_work_order`, `authorize_references` |
| `tests/security/test_scenario1_idor.py` | Scenario 1 test suite (32 tests) |
| `docs/security/RBAC_ABAC_MATRIX.md` | This document |

No existing route, service or model was changed. The helpers are not applied to the
routes yet (section 9).

## 3. Model

- RBAC: user, role, permissions (tables `roles`, `permissions`, `role_permissions`).
  The seeded keys are `users:manage`, `substations:read`, `substations:write`,
  `grid:control`, `alerts:view`, `audit:read`. There are no keys for assets, work
  orders, telemetry or the assistant yet (section 6).
- ABAC attributes: user role, user `substation_id`, object `substation_id`, work
  order `assigned_to_id`, account active flag.

## 4. How the helpers work

`@require_permission("assets:write")` (or `Depends(permission_dependency("assets:write"))`)
reads `user.role.permissions`, so no role name is hard-coded. A refusal returns 403
and writes an `ACCESS_DENIED` entry to the audit trail.

| Subject | Object rule |
|---|---|
| Admin, SuperAdmin | Every substation (same as the current routes) |
| Any other role with a substation | The object must be in that substation |
| Any other role without a substation | Refused (fail closed) |
| Technician without a substation | Only work orders assigned to them, and assets linked to those |
| Unknown id, non-admin | 403, the same answer as a foreign id (ids cannot be probed) |
| Unknown id, admin | 404 |
| Inactive account | Refused |

Each refusal records the user, the IP address, the reason and, when they exist, the
substation, asset and work order ids. The IP comes from the connection unless
`AUDIT_TRUST_PROXY_HEADERS=true`.

## 5. Endpoint matrix

Roles: A = Admin, SA = SuperAdmin, E = Engineer, T = Technician.
"Any user" means any authenticated, active user.

| Endpoint | Allowed today | Proposed permission | Object rule today | Basis |
|---|---|---|---|---|
| POST /assets | A, SA, E, Operator, or key `assets:write` / `substations:write` | assets:write | New asset must be in the user's substation | code |
| GET /assets | Any user | assets:read | Substation scope; T without substation sees assets of own work orders | code |
| GET /assets/summary | Any user | assets:read | Same scope | code |
| GET /assets/spatial/radius | Any user | assets:read | Same scope | code |
| GET /assets/{id} | Any user | assets:read | Foreign asset gives 403, unknown gives 404 | code |
| PUT /assets/{id} | Same as POST | assets:write | Foreign asset gives 403; moving it to another substation gives 403 | code |
| DELETE /assets/{id} | A, SA (route body not fully read) | assets:delete | Substation scope | scan |
| POST /work-orders | A, E | workorders:create | Order's substation must be the user's | code |
| GET /work-orders | Any user | workorders:read | Substation scope; T sees only assigned orders | code |
| GET /work-orders/{id} | Any user | workorders:read | Foreign substation, or not assigned (T): 403; unknown: 404 | code |
| POST /work-orders/{id}/assign | A, E | workorders:assign | Substation scope; assignee must be T or E of the same substation | code |
| PUT /work-orders/{id}/status | Any user | workorders:update_status | Substation scope; T only own orders; invalid transition gives 422 | code |
| GET /audit-logs, /audit-logs/{log_id} | A, SA | audit:read | None | code |
| POST /auth/register | No authentication; `role_name` comes from the request body | users:manage | None | scan (finding F1) |
| POST /auth/login | Public, rate limited | none | None | scan |
| POST /auth/refresh | Public (refresh token in the body) | none | None | scan |
| POST /auth/logout | Any user | none | Revokes the caller's own token | scan |
| GET /auth/me | Any user | none | Own profile | scan |
| GET /auth/users | A, SA, E | users:read | E with a substation sees only that substation; E without one sees all | scan |
| GET /substations, /substations/{substation_id} | Any user | substations:read | Substation scope; T handled separately | scan |
| POST /telemetry/ingest | Device or user (`_require_ingest_auth`) | telemetry:ingest | Not read | scan |
| POST /telemetry/ingest/file | Any user (no role check seen) | telemetry:ingest | Not read | scan |
| GET /telemetry/history, /latest, /status, /alerts | Any user | telemetry:read, alerts:view | Not read | scan |
| POST /telemetry/alerts/{alert_id}/acknowledge | A, SA, E | alerts:acknowledge | Not read | scan |
| GET /telemetry/stream | No `get_current_user` seen | telemetry:read | Not read | scan |
| POST /api/v1/ai/assistant/query | A, E, T | assistant:use | Not applicable | scan |
| GET, POST /api/v1/ai/assistant/sessions | A, E, T | assistant:use | Owner check not read | scan |
| GET, PATCH, DELETE /api/v1/ai/assistant/sessions/{session_id} | A, E, T | assistant:use | Owner check not read (finding F9) | scan |
| GET /api/v1/ai/assistant/history | A, E, T | assistant:use | Described as scoped by user | scan |
| GET /api/v1/ai/assistant/manuals, /manuals/{document_name} | A, E, T | assistant:use | Not applicable | scan |
| POST /api/v1/ai/assistant/manuals/ingest | A, SA, E | assistant:manage_manuals | Not applicable | scan |
| GET /, /health, /docs, /redoc, /openapi.json | Public | none | None | code |

## 6. Proposed permission keys and grants

New keys: `assets:read`, `assets:write`, `assets:delete`, `workorders:read`,
`workorders:create`, `workorders:assign`, `workorders:update_status`,
`telemetry:read`, `telemetry:ingest`, `alerts:acknowledge`, `users:read`,
`assistant:use`, `assistant:manage_manuals`. Existing keys stay: `users:manage`,
`substations:read`, `substations:write`, `grid:control`, `alerts:view`, `audit:read`.

| Role | Proposed grants |
|---|---|
| Admin | Every key |
| Engineer | All keys except `assets:delete`, `users:manage` and `audit:read` |
| Technician | `assets:read`, `workorders:read`, `workorders:update_status`, `substations:read`, `telemetry:read`, `alerts:view`, `assistant:use` |

Technicians keep the extra limits from section 4 (own work orders only) and the
allowed status transitions enforced by the work order service. Changing grants means
changing `seed_roles.py` and the existing databases.

## 7. IDOR defense

| Attack | Defense |
|---|---|
| Change `asset_id` in the URL to another substation's asset | `authorize_asset` returns 403 and logs it |
| Change `work_order_id` in the URL | `authorize_work_order` returns 403 and logs it |
| Put a foreign `asset_id`, `work_order_id` or `substation_id` in a payload | `authorize_references` returns 403 |
| Move an asset to another substation with an update | Refused by the asset service (403) |
| Guess ids to learn which exist | Same 403 for unknown and foreign ids (non-admin) |
| Technician opens another technician's work order | 403 |
| Account without a substation | Refused (fail closed) |

`test_scenario1_idor.py` runs these attacks against the new helpers on a probe app
(part A) and against the real routes (part B).

## 8. Findings from the code review

Not all of these were confirmed by running the application.

| Id | Finding |
|---|---|
| F1 | `POST /auth/register` shows no authentication and builds the role from the request body. If nothing else blocks it, anyone can register as Admin. Verify first, then ignore `role_name` for public registration or require `users:manage`. |
| F2 | `_get_user_substation_scope` returns `None` (no restriction) for non-admin users without a substation, while the `User` model comment says NULL means global. The new helpers refuse these users instead. The team must choose one rule. |
| F3 | The existing services return 404 for a missing id and 403 for a foreign id, so ids can be enumerated. |
| F4 | Existing 403 responses are not written to the audit trail. The new helpers log them. |
| F5 | Role names are hard-coded in many routes while the permission tables are mostly unused. `SuperAdmin` and `Operator` appear in code but are not seeded. |
| F6 | `extract_client_ip` trusts the first `X-Forwarded-For` value, which a client can forge, so audit IP addresses can be forged. |
| F7 | `GET /auth/users` lists every user to an Engineer who has no substation. |
| F8 | `GET /telemetry/stream` showed no `get_current_user`. It may authenticate another way; verify. |
| F9 | The assistant session routes were not checked for owner validation (possible IDOR on `session_id`). |
| F10 | `ALLOWED_ASSISTANT_ROLES` excludes SuperAdmin, while the manual upload check includes it. |

## 9. Rollout plan (not part of this change)

1. Decide F1 and F2 first.
2. Add the new keys to `seed_roles.py` and migrate existing databases.
3. Replace the role-name checks route by route with `require_permission`. The two
   existing RBAC test files seed only two permissions, so their fixtures must grant
   the new keys.
4. Replace `_get_user_substation_scope` with the `authorize_*` helpers.
5. Extend the scenario tests to every row marked `scan` above.

## 10. Testing

```
python -m pytest tests/security/test_scenario1_idor.py -v
```