# Audit Logging Specification

Sprint 4, Lane 6 (AppSec & API Security)
Reference: OWASP Top 10 2021, A09 Security Logging and Monitoring Failures

## 1. Purpose

Record every state-changing API call (POST, PUT, PATCH, DELETE) in a log that
nobody can rewrite or delete through the application, and that shows any
tampering when someone manages to edit it directly in the database.

## 2. Deliverables

| File | Role |
|---|---|
| `backend/src/models/audit_log.py` | `AuditLog` table and the database triggers that make it write-once |
| `backend/src/services/audit_service.py` | Hash chain: `append_entry`, `compute_entry_hash`, `verify_chain` |
| `backend/src/middleware/audit_logger.py` | `AuditMiddleware`, row-change capture and the asynchronous writer |
| `backend/src/routes/audit.py` | Admin-only, read-only query API |
| `tests/security/test_audit_immutability.py` | 45 security tests |

One existing file was changed: `backend/src/models/__init__.py` (two lines, to
register `AuditLog` so the table is created with the others). The middleware
and the router are not wired into `main.py` yet (section 10).

## 3. What is recorded

| Field | Content |
|---|---|
| `created_at` | Time of the request (UTC), set when the request ends |
| `user_id`, `user_email` | From the JWT (`user_id`, `sub`); empty for anonymous or forged tokens |
| `ip_address` | Client address (see section 9 for proxies) |
| `method`, `path`, `status_code` | What was called and how it ended, including failures |
| `action_type` | `CREATE`, `UPDATE` or `DELETE` |
| `resource_type`, `resource_id` | Table and primary key of the first changed row, or taken from the path |
| `before_data`, `after_data` | JSON diff of the changed rows (old and new values) |
| `prev_hash`, `entry_hash` | Hash chain links |

## 4. How a request is audited

1. The middleware skips everything except POST, PUT, PATCH and DELETE.
2. A SQLAlchemy `after_flush` listener collects the changed columns (old and
   new value) for the current request. No extra query is made.
3. When the response is sent, the middleware builds one small dictionary and
   puts it on a queue. This takes microseconds and never touches the database.
4. One background thread takes entries from the queue and appends them to the
   chain, so the chain stays in order.

Values of columns whose name contains `password`, `secret`, `token` or `hash`
are stored as `[REDACTED]`. The `updated_at` column is ignored in diffs.

## 5. Immutability (write-once, read-many)

| Layer | Rule |
|---|---|
| Database | Triggers block UPDATE and DELETE on `audit_logs` (PostgreSQL also blocks TRUNCATE) |
| API | `routes/audit.py` has GET endpoints only; POST, PUT, PATCH and DELETE return 405 |
| Schema | No foreign key to `users`, so deleting a user never tries to touch audit rows |

Anyone who owns the table can still drop the trigger. The hash chain detects
what happens after that (section 6), and section 11 shows how to take the
privileges away from the application account.

## 6. Hash chain

`entry_hash` is the SHA-256 of the entry's fields plus `prev_hash`, serialized
as canonical JSON. The first entry uses 64 zeros as `prev_hash`.
`verify_chain` walks the table in order and reports the first entry that does
not fit.

| Attack | Detected how |
|---|---|
| An entry is edited | Its recomputed hash differs from `entry_hash` |
| An entry is deleted from the middle | The next entry's `prev_hash` no longer matches |
| A forged entry is appended | Its `prev_hash` does not match the last real entry |
| An entry is edited and its hash is recomputed | The next entry's `prev_hash` still points at the old hash |
| The last entries are deleted | Not detected by the chain alone; the trigger blocks it and section 11 adds an external anchor |

## 7. Asynchronous writes (5 ms budget)

- The request path only builds a dictionary and calls `queue.put_nowait`.
- The queue holds 10,000 entries. If it is full, the entry is dropped and
  `dropped` is incremented (a `critical` message is logged); the request is
  never delayed.
- If a write fails, `failed` is incremented and the writer keeps running.
- Both counters are returned by `GET /audit/verify`, so lost entries are visible.
- On PostgreSQL an advisory lock serializes writers, so several worker
  processes cannot fork the chain.

## 8. Audit API (administrators only)

Allowed roles: `Admin` and `SuperAdmin`, the same roles that already have
global visibility in `routes/assets.py`. Everyone else receives 403.

| Endpoint | Purpose |
|---|---|
| `GET /audit/logs` | Search, newest first. Filters: `date_from`, `date_to`, `user_id`, `action_type`, `resource_type`. Paging: `page`, `limit` (max 200) |
| `GET /audit/logs/{id}` | One entry |
| `GET /audit/verify` | Run the chain validator and show the dropped and failed counters |

Invalid filters give 422, and a reversed date range gives 400. Dates without a
time zone are treated as UTC.

## 9. Security decisions

- Failed requests (401, 403, 404, 500) are logged too, because attempts matter.
- The user is read from the JWT signature without checking expiry, so an
  expired but genuine token still identifies who tried the action. A token
  signed with another key identifies nobody.
- `X-Forwarded-For` is ignored unless `AUDIT_TRUST_PROXY_HEADERS=true`, because
  clients that reach the app directly can forge that header. When it is enabled,
  the last address in the header (added by our own proxy) is used.
- GET requests are not audited. Reads are out of scope for this task.
- The writer thread never audits itself.

## 10. Integration plan (not part of this change)

```python
# backend/src/main.py
from .middleware.audit_logger import AuditMiddleware
from .routes.audit import router as audit_router

app.add_middleware(AuditMiddleware)
app.include_router(audit_router)
```

Order matters. `add_middleware` wraps what was added before it, so add
`TenantGuardMiddleware` first (if it is adopted), then `AuditMiddleware`, then
CORS. This way CORS stays outermost and the audit log also records requests
rejected by the tenant guard.

The `audit_logs` table and its triggers are created by the existing
`Base.metadata.create_all` call at startup. Set `AUDIT_TRUST_PROXY_HEADERS=true`
only when the app runs behind a trusted reverse proxy.

## 11. Hardening recommendations

1. Take the rewrite privileges away from the application account:

```sql
REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM gridguard_app;
GRANT INSERT, SELECT ON audit_logs TO gridguard_app;
GRANT USAGE ON SEQUENCE audit_logs_id_seq TO gridguard_app;
```

   The sequence name may differ depending on how the table was created.

2. Store the latest `entry_hash` outside the database on a schedule (for
   example in a separate log service or an append-only bucket). This is the
   only way to detect that the newest entries were removed.
3. Test the PostgreSQL triggers once on a scratch database (never on real
   data). Each statement must fail with "audit_logs is append-only":

```sql
UPDATE audit_logs SET path = 'x';
DELETE FROM audit_logs;
TRUNCATE audit_logs;
```

4. Alert when `dropped_entries` or `failed_entries` is above zero.
5. Plan retention: the log can only grow, so decide on partitioning or archiving.

## 12. Known limitations

- Only calls that go through the API are audited. Direct database changes are
  not, although edits to the audit table itself are detected.
- Entries still in the queue are lost if the process is killed abruptly.
- The before/after diff covers columns of rows loaded by the application.
  Bulk statements that bypass the ORM unit of work are not captured.
- The row-change capture follows the first changed row for `resource_type`
  and `resource_id` when one request changes several tables.
- `GET /audit/verify` reads the whole table, so it is slow on very large logs.
- The PostgreSQL triggers are covered by a definition check in the tests, and
  are verified for real only by the manual step in section 11.

## 13. Testing

```
python -m pytest tests/security/test_audit_immutability.py -v
```

The suite covers the database triggers, the hash chain detection cases, the
middleware (user, IP, time, diff, redaction), the latency budget and the queue
behaviour, and the read-only admin API.