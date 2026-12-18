# Deployment

How to build, configure, migrate and health-check the system. Day-to-day operation (uploads, runs,
recovery) is in [OPERATIONS.md](OPERATIONS.md); what the deployer must add around it (TLS, disk
encryption, retention) is in [SECURITY.md](SECURITY.md).

## What runs

| Service | Image | Port | Role |
| --- | --- | --- | --- |
| `migrate`, `demo` | as `api` | none | Run once and exit: the schema, and (profile `demo`) the demonstration data |
| `postgres` | `postgres:15-alpine` | 5432 | System of record, including the append-only `audit` schema |
| `redis` | `redis:7-alpine` | 6379 | Dashboard cache and rate-limit counters (both fail open) |
| `api` | built from `docker/api.Dockerfile` | 8000 | The FastAPI engine |
| `web` | built from `frontend/Dockerfile` | 8080 | nginx: the dashboard, and a proxy for `/api` and `/health` |

Both built images are multi-stage, based on slim images, run as a non-root user and define a
`HEALTHCHECK`. Volumes: `postgres_data`, `redis_data` and `uploads_data` (the stored statement files).

## First start

```bash
cp .env.example .env                     # change POSTGRES_PASSWORD (see the table below)
docker compose up -d --build
docker compose exec api python -m recon.cli.create_api_key --name admin --role ADMIN
```

`docker compose up` starts `postgres` and `redis`; then `migrate`, which runs `alembic upgrade head` and
exits; then `api`, only if the migration succeeded; then `web` once the API is healthy. A migration is
transactional, so a failed one leaves the old schema in place and the API down, not half upgraded. To
keep a rollout in two deliberate steps, run `docker compose run --rm migrate` first and start the rest
afterwards. `alembic upgrade head` on an empty database builds everything (CI does this on every push).

`docker compose --profile demo up` also runs `demo`, which loads the demonstration data once and prints
three API keys. It does nothing if the data is already there.

## Configuration

Everything is an environment variable (in `.env`, read by compose) or a YAML file under `config/`.
Only the variables below are read by the code.

| Variable | Default | Meaning |
| --- | --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | `recon`, `recon_app`, none | Used by compose to create the database; the password is required |
| `DATABASE_URL` | built by compose from the three above; required elsewhere | The address the API and Alembic use; `postgresql://` and `postgres://` are accepted. Set it for an external database, or if the password needs percent-encoding |
| `POSTGRES_HOST_PORT`, `REDIS_HOST_PORT`, `API_HOST_PORT`, `WEB_HOST_PORT` | 5432, 6379, 8000, 8080 | Ports on the host. The first two are bound to 127.0.0.1 only |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS` | 10, 20, 30 | Connection pool |
| `REDIS_URL` | unset | Cache and rate limiting; with it unset or Redis down, the cache misses and the limiter lets requests through |
| `DASHBOARD_CACHE_TTL_SECONDS` | 30 | Dashboard summary cache |
| `RATE_LIMIT_PER_MINUTE`, `RATE_LIMIT_UPLOAD_PER_MINUTE` | 120, 10 | Per key (or client address) |
| `RECON_UPLOAD_DIR` | `/var/lib/recon/uploads` | Where accepted files are kept |
| `INGEST_BATCH_SIZE` | 10000 | Rows read, stored and normalised at a time; bounds memory for a file of any size |
| `RECON_KEEP_FILES_IN_DATABASE` | off | Also keep each accepted file, gzipped, in `stored_files`, so it can be verified after the disk is wiped. On in `render.yaml` |
| `RECON_CONFIG_DIR` | found automatically | Directory holding `banks/`, `matching/`, `exceptions/`, `anomaly/`, `calendars/` |
| `BANK_CONFIG_RELOAD_SECONDS` | 2 | How often bank configuration files are checked for changes |
| `EXCEPTION_RATE_ALERT_THRESHOLD`, `SUSPICIOUS_MATCH_RATE_THRESHOLD` | 0.05, 0.995 | Override `config/anomaly/rules.yaml` |
| `TEST_DATABASE_URL` | unset | Tests and benchmarks only; the database name must end in `_test` |

Behavioural settings live in YAML, are validated against a schema or Pydantic model at load time and
are versioned: `config/banks/<bank>.vN.yaml` (columns, formats, time zone, tolerances, fee schedule,
settlement expectations), `config/matching/weights.yaml` (scoring weights and thresholds),
`config/exceptions/taxonomy.yaml` (categories, SLAs, tiers, value thresholds),
`config/anomaly/rules.yaml`, `config/calendars/in-<year>.yaml` (2026 and 2027). A bank file is hot-swapped with
`POST /api/v1/admin/banks/reload` (or picked up within `BANK_CONFIG_RELOAD_SECONDS`); validate it first
with `python -m recon.cli.validate_bank_config <file> --sample <statement>`.

## Health checks

| Endpoint | Meaning |
| --- | --- |
| `GET /health/live` | The process is up. Used by the container health check |
| `GET /health/ready` | The database answers (otherwise 503). Redis is reported (`ok`, `down` or `not_configured`) but never makes the service unready |

Both are public, through the API (`:8000`) and through the dashboard's proxy (`:8080/health/...`).
`docker compose ps` shows `healthy` for `postgres`, `redis`, `api` and `web` once the system is up.

## Hosted: Vercel, Render and Neon

| Part | Where | Set up by |
| --- | --- | --- |
| Dashboard | Vercel | `frontend/vercel.mjs` |
| Engine | Render, from `docker/api.Dockerfile` | `render.yaml` |
| Database | Neon, PostgreSQL 15 or newer | `make deploy-data` |

The browser only talks to the Vercel address, which forwards `/api` and `/health` to the engine as nginx
does under Docker: no CORS, and the same security headers. There is no Redis: the cache and the rate
limiter live in the engine process, which is right for a single instance.

1. **Neon.** Create a project in Frankfurt (or change `region` in `render.yaml` to match) and copy its
   connection string. Keep it out of git.
2. **Schema and data**, from this machine with Docker running:

   ```bash
   export TARGET_DATABASE_URL='postgresql://...'
   make deploy-data
   ```

   It migrates the database, plays six weeks of history locally, copies it over and prints three API keys
   once. Run it again for data that ends today: it asks before replacing, and the keys keep working. Keys
   that belong to a named user are replaced with the rest.
3. **Render.** New, Blueprint, this repository. It asks for `DATABASE_URL`: the Neon string. When it is
   live, `https://<service>.onrender.com/health/ready` answers `"database":"ok"`.
4. **Vercel.** Import this repository with `frontend` as the root directory and one environment variable,
   `RECON_API_URL`: the Render address. Without it the build stops and says so. Changing it needs a
   redeploy.

A push to `main` deploys both. Migrations do not run by themselves: before pushing one, run
`docker run --rm -e DATABASE_URL recon-api alembic upgrade head` with Neon's direct address (the one
without `-pooler`). To check the result in a real browser: `cd frontend &&
RECON_E2E_URL=https://... RECON_E2E_KEY=... npm run e2e`, which assigns two exceptions and decides one match.

Limits of the free plans: the engine sleeps when idle and the first visit waits about a minute for it; a
background run is lost if it sleeps mid-way; a request may take 120 seconds through Vercel. Anyone with
the address can reach the sign-in page, so hand out only the `seed-viewer` key, which cannot change
anything.

## Tests and CI in containers

`docker-compose.test.yml` is an overlay for CI and local runs: a separate database (`recon_test`), no
published ports, no restart policy, and the API and dashboard not started.

```bash
docker compose -f docker-compose.yml -f docker-compose.test.yml up -d postgres redis
make migrate-test            # (or run alembic against recon_test)
make check                   # black, ruff, mypy, pytest
```

`.github/workflows/ci.yml` does the same with service containers and adds the golden gate (including
the slow runs), the 80% coverage floor, a clean-database migration, validation of every bank
configuration, the dashboard's checks, and a build of both images.

## Upgrades and backups

- **Upgrade:** build the new images, `docker compose up -d` (which migrates first). Every migration has a
  downgrade; the first cannot drop the shared `recon_audit` role while other databases in the same
  cluster still use it, so rolling all the way back is a manual step.
- **Backups:** standard PostgreSQL practice (`pg_dump` or physical backups) plus the `uploads_data`
  volume. The audit schema is in the same database, so after a restore compare `GET /api/v1/audit/anchors`
  with the anchors you saved earlier.
- **Partitions:** monthly partitions exist through December 2027; add next year's in a migration
  before it starts (rows beyond land in the default partition and still work).
- **Production notes:** do not publish 5432 or 6379; terminate TLS in front of `web`; use encrypted
  volumes; store audit anchors off the database host (`SECURITY.md`).
