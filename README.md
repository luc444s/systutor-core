# systutor-core

Plugin routers use the plugin namespace by default. Established external URL
contracts may opt in to their declared path with
`context.register_router(router, absolute=True)`; runtime enabled-state
protection still applies.

Kernel for SYSTUTOR: an infrastructure framework for multi-tenant
applications whose business logic lives in pluggable modules. Distributed
under the MIT license.

## Scope

The kernel provides:

- **Authentication**: JWT issuance and validation, user management,
  password hashing.
- **RBAC**: declarative permission catalog with per-tenant roles.
- **Multi-tenancy**: active isolation by `tenant_id` and `branch_id`.
- **Audit**: persistent `audit_log` with actor, entity, result, and
  correlation identifiers.
- **Events**: in-process event bus with persistent `event_log` and
  `event_outbox`, a Redis-free testable dispatcher, and a Dramatiq worker.
- **Plugin runtime**: manifest-based discovery, strict validation,
  dependency resolution, lifecycle states (discovered, validated,
  installed, enabled, disabled, failed, uninstalled), per-plugin
  migrations, and lifecycle hooks.
- **Documents**: per-entity document versioning with PDF rendering and
  signed download URLs.
- **Signatures**: signature sessions with evidence records.
- **SDK** (`systutor.sdk`): plugin context, permission/event/route
  registration.
- **Contracts** (`systutor.contracts`): shared event, audit, and plugin
  contracts.

The kernel deliberately contains no business domain logic. Business
modules are external plugins that declare identity, version, permissions,
events, and their own migrations.

## Repository layout

```text
src/systutor/
├── kernel/       auth, audit, documents, events, permissions, plugins,
│                 signatures, tasks, tenants
├── core/         config, database, errors, lifecycle, logging,
│                 pagination, request_context, cache
├── api/          dependencies, demo seed, v1 management APIs
├── contracts/    shared contracts
└── sdk/          plugin SDK
app/              reference FastAPI application
tests/            kernel test suite (SQLite, no business plugins)
```

## Installation

Python 3.12 or newer.

```bash
python3 -m pip install -e ".[dev]"
```

### Migrations

```bash
alembic -c alembic.ini upgrade head
alembic -c alembic.ini history
```

## Configuration

Settings are resolved from environment variables prefixed with
`SYSTUTOR_`. A `.env` file at the repository root is loaded automatically;
see `.env.example`.

| Variable | Default | Purpose |
|---|---|---|
| `SYSTUTOR_DATABASE_URL` | `postgresql+psycopg://postgres:postgres@localhost:5432/systutor` | SQLAlchemy database URL |
| `SYSTUTOR_REDIS_URL` | `redis://localhost:6379/0` | Redis for cache and worker |
| `SYSTUTOR_JWT_SECRET_KEY` | `change-me` | JWT signing key (required in production) |
| `SYSTUTOR_PLUGINS_DIR` | `<repo>/plugins` | Plugin discovery directory |
| `SYSTUTOR_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated CORS origins |
| `SYSTUTOR_API_PREFIX` | `/api/v1` | API prefix |

### Connection pool

`build_engine` and `build_async_engine` use configurable pool settings:

| Variable | Default | Purpose |
|---|---|---|
| `SYSTUTOR_DB_POOL_SIZE` | `10` | Persistent connections per engine |
| `SYSTUTOR_DB_MAX_OVERFLOW` | `10` | Extra connections under burst |
| `SYSTUTOR_DB_POOL_TIMEOUT` | `15` | Seconds to wait for a free connection |
| `SYSTUTOR_DB_POOL_RECYCLE` | `1800` | Recycle connections after N seconds |
| `SYSTUTOR_DB_POOL_PRE_PING` | `true` | Validate connections on checkout |
| `SYSTUTOR_DB_POOL_USE_LIFO` | `true` | Reuse the most recently used connection |
| `SYSTUTOR_DB_ASYNC_POOL_SIZE` | `2` | Async pool size (readiness) |
| `SYSTUTOR_DB_ASYNC_MAX_OVERFLOW` | `2` | Async pool overflow (readiness) |
| `SYSTUTOR_DB_STATEMENT_TIMEOUT_MS` | `5000` | PostgreSQL `statement_timeout` |
| `SYSTUTOR_THREADPOOL_TOKENS` | `40` | AnyIO threadpool tokens for sync endpoints |
| `SYSTUTOR_CONCURRENCY_LIMIT` | `40` (per worker) | Max in-flight HTTP requests per process; excess gets immediate 503 + `Retry-After`. Defaults to `SYSTUTOR_THREADPOOL_TOKENS`. `0` disables |
| `SYSTUTOR_CONCURRENCY_RETRY_AFTER_SECONDS` | `1` | `Retry-After` value sent with 503 `overloaded` responses |
| `SYSTUTOR_AUTH_CACHE_ENABLED` | `true` | Cache authenticated tenant context |
| `SYSTUTOR_AUTH_CACHE_TTL_SECONDS` | `30` | TTL for the auth/permission cache |

Sizing rule:

```text
workers x (pool_size + max_overflow) <= PostgreSQL max_connections - reserved
```

With multiple workers or instances, use PgBouncer (transaction pooling) or
reduce the per-worker pool. The defaults (10 + 10 = 20 per process) leave room
for four processes on the default PostgreSQL `max_connections=100`.

`get_db_session` is an async dependency even though the SQLAlchemy session is
sync: its cleanup runs on the event loop, so a saturated threadpool cannot
queue the `session.close()` behind requests waiting for a connection. This
prevents the pool deadlock that appears under high concurrency.

When the pool is saturated, the API returns **503 `database_busy` with
`Retry-After: 1`** instead of a generic 500.

### Backpressure (concurrency limit)

Accepting every request only moves the wait into a queue:
`latency ~= concurrency / throughput` (e.g. 2000 concurrent requests at
~68 writes/s ~= 29 s for the last request in line). To avoid that,
`ConcurrencyLimitMiddleware` admits at most `SYSTUTOR_CONCURRENCY_LIMIT`
requests per process and rejects the rest **immediately** with
**503 `overloaded` + `Retry-After: 1`**. A fast rejection clients can
retry is better than a request hanging for tens of seconds.

- The limit is **per uvicorn worker**: total admitted concurrency is
  `limit x workers`. Keep it at or below `SYSTUTOR_THREADPOOL_TOKENS` so
  rejection happens before requests pile up in the threadpool or the
  connection pool. For a 2-core target with 2 workers: `limit 40 x 2 = 80`.
- Liveness probes (`/system/health`, `/system/health/live`) bypass the
  limiter so load balancers do not kill a healthy process.
- Belt and braces at the server: also start uvicorn with
  `--limit-concurrency <limit x workers>` so excess connections are
  refused at the socket level, e.g.
  `uvicorn app.main:app --workers 2 --limit-concurrency 80`.

`GET /system/health/live` is an async liveness probe that never touches the
database. `GET /system/ready` uses the async engine to check PostgreSQL, so a
saturated sync threadpool does not produce false readiness failures.

### Auth cache

`build_tenant_context` caches permissions and warehouse scope per user for
`SYSTUTOR_AUTH_CACHE_TTL_SECONDS`. The cache uses Redis when available and the
in-memory backend otherwise. Role and user updates bump a per-tenant version,
invalidating all cached contexts for that tenant without scanning keys.

Role creation intentionally does not invalidate the cache: creating a role does
not change any existing assignment.

## Host applications

A host application adds its own settings by subclassing `Settings` and
registering a factory before the first call to `get_settings()`:

```python
from fastapi import FastAPI

from systutor.core.config import Settings, get_settings, register_settings_factory
from systutor.core.lifecycle import bootstrap_app_state, lifespan


class AppSettings(Settings):
    business_flag: bool = True


register_settings_factory(AppSettings)

app = FastAPI(lifespan=lifespan)
settings = get_settings()
bootstrap_app_state(app, settings)
```

All kernel internals obtain configuration through `get_settings()`, so
host-specific options propagate without the kernel depending on any
business domain. Host applications that need to reuse the base
environment resolution can build their subclass with
`env_settings_kwargs()`.

Plugins are discovered from `settings.plugins_dir`. Enabled plugin routes
are mounted under `<api_prefix>/plugins/<plugin_id>`.

## Plugin contract

A plugin is a directory containing a `plugin.json` manifest:

```json
{
  "id": "example",
  "name": "Example",
  "version": "0.1.0",
  "api_version": "1",
  "requires": [],
  "backend_entrypoint": "backend.plugin:register",
  "frontend_entrypoint": "frontend/register.ts",
  "permissions": ["example.record.read"],
  "events": ["example.record.created"]
}
```

The backend entrypoint exposes a `register` function:

```python
from systutor.sdk import PluginContext


def register(context: PluginContext) -> None:
    context.register_permissions(["example.record.read"])
    context.register_events(["example.record.created"])
```

Permissions must be namespaced by plugin id. Migrations live in
`migrations/` and are applied in order when the plugin is enabled.

## Realtime events

The kernel exposes tenant-scoped push notifications without extra brokers:

- `systutor.kernel.realtime.publish(db, tenant_id=..., topic=..., event=..., payload=...)`
  queues a PostgreSQL `NOTIFY` inside the caller's transaction, so subscribers
  only see committed changes.
- `GET /api/v1/core/realtime/events?topic=...` is an authenticated SSE stream
  backed by `asyncpg` `LISTEN`. It filters by tenant and topic and sends
  heartbeats.
- The shell client provides `subscribeSystutorEvents({ topic, onEvent, onOpen })`,
  which reconnects automatically and works with the bearer token.

Hosts should publish after the business mutation and before committing:

## Reference application

```bash
uvicorn app.main:app --reload
```

Endpoints:

- `GET /api/v1/system/health`
- `GET /api/v1/system/ready`
- `POST /api/v1/auth/login`
- `GET /api/v1/core/users` (requires `core.users.read`)

### Demo seed

```bash
python3 -c "
from app.main import app
from systutor.api.seed import seed_demo_data
from systutor.core.database import build_session_factory

settings = app.state.settings
with build_session_factory(settings)() as db:
    print(seed_demo_data(db, settings, app.state.plugin_runtime.list_results()))
"
```

Default credentials: `admin@example.com` / `ChangeMe123!` (change in
production).

## Development

```bash
python3 -m pytest tests -q
ruff check .
python3 -m pyright
```

Tests run on SQLite with `TestClient`. Test plugins are generated in
temporary directories (`tests/conftest.py`).

## API stability

The `systutor.*` namespace is the public API. Signature changes are
breaking for host applications and must be versioned as dependencies.

## License

MIT. See `LICENSE`.
### Platform tenant administration

Users with `core.platform.admin` can list and create organizations through
`/api/v1/core/tenants`, enable or disable them, and manage tenant users, role
assignments, and role permissions through the nested `/users` and `/roles`
resources. Tenant creation atomically provisions the `MAIN` branch and the
`tenant_admin` role. Cross-tenant access is not available through the ordinary
tenant-scoped core APIs.
