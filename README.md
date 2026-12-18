# Automated Reconciliation Engine for Multi-Bank Settlement

## What this is

A reconciliation engine for a payment aggregator settling through several banks. It ingests
internal ledger files and bank statements (CSV, SWIFT MT940, ISO 20022 CAMT.053), normalises them
to one canonical model, matches them in stages (exact, cross-currency and split/netted groups,
fuzzy, rule-based), classifies everything left over into 19 exception categories, routes and
auto-resolves those exceptions by tier and SLA, raises anomaly alerts, and records every step in a
hash-chained audit trail. Seven banks are configured (`config/banks/`); adding one is a YAML file.

## Status

**Backend: complete to the specification except where stated below. Web dashboard: built (`frontend/`).**

| Area | State |
|---|---|
| Ingestion, normalisation, matching, exceptions, audit, anomalies, FX, reports, API | Built and tested (about 1,390 backend test cases, 88 dashboard tests and 2 browser tests, 95% coverage) |
| Golden dataset and CI gate | Built (`data/golden/manifest.json`, 194 planted scenarios) |
| Performance (A6.1) | Parsing and end-to-end ingestion (118,000 records/min) meet their targets; fuzzy matching meets 60 s at 188,000 records. **Not met:** exact matching of 500,000 records (34.6 s against 10 s) and fuzzy at 500,000 (75.9 s). Memory: a 1.1 million row file ingests in 1.85 GB (limit 2 GB). Details and method in [docs/PERFORMANCE.md](docs/PERFORMANCE.md) |
| Web dashboard | Built: an overview that leads with deadlines and value at risk, exceptions with search, bulk assignment and side-by-side records, keyboard match review, alerts, audit trail with diffs and chain verification, files with upload, runs. Light and dark themes, strict CSP, key held in memory only ([frontend/README.md](frontend/README.md)) |
| TLS, encryption at rest, retention tiering | Deployment responsibilities, see [docs/SECURITY.md](docs/SECURITY.md) |
| CAMT.053 XSD validation, RBI escrow tracking | Not implemented ([DD-02](docs/ENGINEERING_LOG.md)) |
| Simulation | Written, with a runnable scoring review (`make review`): [docs/SIMULATION.md](docs/SIMULATION.md). The game layer (accounts, hosted leaderboard) is a design |

The specification it was built from had errors and contradictions; each one found, and how it was
resolved, is in [docs/ENGINEERING_LOG.md](docs/ENGINEERING_LOG.md).

## Quick start

Needs Docker, and Python 3.11 for running tests on the host.

```bash
cp .env.example .env                       # then change POSTGRES_PASSWORD
docker compose --profile demo up --build   # database, API, dashboard and demonstration data
```

When the log prints three API keys (about two minutes after the images are built), open
`http://localhost:8080` and paste one in: `seed-admin` can do everything. Lost the keys? `make demo-keys`
prints new ones.

The demonstration data is six weeks of a small reconciliation desk, ending now: about 15,000 records
from seven banks, a bank file that arrived in a new layout, a settlement batch that was sent twice, and
this morning's open queue. The files, the people and their working pace are invented; every match,
exception, alert and audit entry was made by the engine from them
([`samples/story_player.py`](src/recon/samples/story_player.py)). Its deadlines are real, so after a day
the queue is overdue: `make demo-fresh` starts again from now.

Without `--profile demo` the same command starts an empty system; create a key with
`make api-key NAME=me ROLE=ADMIN`. The API documents itself at `http://localhost:8000/docs`. If a port is
taken (a local PostgreSQL on 5432 is the usual case), set `POSTGRES_HOST_PORT` or the others in `.env`.

### Development

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -c constraints.txt -e ".[dev]" && pre-commit install
make migrate-test                          # creates recon_test in the compose postgres
export TEST_DATABASE_URL="postgresql+psycopg://recon_app:<password>@localhost:5432/recon_test"
make check                                 # black, ruff, mypy --strict, pytest
make web-check                             # dashboard: types, lint, format, tests, build
make golden                                # the golden-dataset gate
make bench                                 # pipeline benchmark against the A6.1 targets
```

## A worked example

```bash
KEY=<an analyst or admin key>
curl -H "X-API-Key: $KEY" -F file=@internal_ledger_hdfc_<date>.csv -F bank_code=HDFC -F format_type=CSV \
     -F source=INTERNAL localhost:8000/api/v1/files/upload
curl -H "X-API-Key: $KEY" -F file=@hdfc_settlement_<date>.csv -F bank_code=HDFC -F format_type=CSV \
     -F source=EXTERNAL -F auto_reconcile=true localhost:8000/api/v1/files/upload
curl -H "X-API-Key: $KEY" "localhost:8000/api/v1/exceptions?status=OPEN"
curl -H "X-API-Key: $KEY" "localhost:8000/api/v1/audit/verify"
```

`python -m recon.cli.golden --write-files data/samples` writes example statement files to try this
with.

## Architecture at a glance

```mermaid
flowchart LR
    F[Bank statements and ledger files<br/>CSV, MT940, CAMT.053] --> I[Ingestion<br/>parse, mask card numbers,<br/>detect format change]
    I --> N[Normalisation<br/>UTC, ISO currency, minor units,<br/>clean references]
    N --> M[Matching, per bank<br/>exact, groups and FX,<br/>fuzzy, rules]
    M --> E[Exceptions<br/>19 categories, tiers, SLA,<br/>auto-resolution]
    E --> D[Dashboard and reports]
    I & N & M & E -.-> A[(Hash-chained audit trail)]
    C[[YAML configuration<br/>banks, weights, SLAs, rules]] --> I & M & E
```

`src/recon/` holds `ingestion`, `normalisation`, `matching`, `excmgmt`, `anomaly`, `fx`, `audit`,
`runs`, `reporting`, `api`, `persistence`; `config/` holds everything that varies per bank or policy;
`migrations/` the hand-written Alembic history; `tests/` the unit, integration, golden, chaos,
security and performance suites; `frontend/` the dashboard. The full design, with a data-flow diagram
and the module map, is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Configuration

Environment variables (`.env`, template in `.env.example`) set connections and limits; behaviour is
YAML under `config/`: one file per bank and version (`banks/hdfc.v1.yaml`: columns, formats, time zone,
tolerances, fee schedule, settlement expectations), scoring weights and thresholds
(`matching/weights.yaml`), exception categories, SLAs and tiers (`exceptions/taxonomy.yaml`), anomaly
rules, and the business-day calendar. Adding a bank is a YAML file; a changed file is picked up without a
restart. The variable table and the hot-swap procedure are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Sample data

Everything is synthetic; no real bank or card data exists in the repository. `src/recon/samples/`
generates statements in all three formats for the seven banks from a seed, and plants a known outcome
for each case: exact, fuzzy and review-band matches, tolerance matches, five split and five netted
settlements, the specification's cross-currency netting example (and its corrected figures), and every one of the 19
exception categories. `data/golden/manifest.json` records the expected outcome of each of the 194
scenarios at the default scale; `--scale N` multiplies the bulk classes (scale 100 gives 33,000 records
and 16,529 scenarios) and the same cases hold. `python -m recon.cli.golden --write-files data/samples`
writes the files; `make seed` loads them into an empty system through the real pipeline.

## Performance

Measured on one development laptop (details and method in [docs/PERFORMANCE.md](docs/PERFORMANCE.md)):
parsing 1.6 to 3.5 million CSV records a minute; end-to-end ingestion 118,000 records a minute; matching
188,000 records in 32 s (exact 11 s, fuzzy 16 s). Not met: exact matching of 500,000 records takes
34.6 s against a 10 s target. Ingestion memory is bounded by the batch size
(`INGEST_BATCH_SIZE`, default 10,000) rather than the file: a 1.1 million row CSV peaked at 1.85 GB.

## Contributing

These are the rules the project follows.

- Branch from `main`; never commit to it. One concern per commit, with a message that says why.
- Every bug fix comes with a regression test that fails without the fix, and an entry (IB-nn) in
  [docs/ENGINEERING_LOG.md](docs/ENGINEERING_LOG.md); every
  deliberate decision gets a DD-nn entry.
- Before pushing: `make check` (black, ruff, `mypy --strict`, pytest), `make golden`, and for dashboard
  changes `make web-check`. CI runs all of them plus the slow golden tests, the coverage floor (80%),
  a clean-database migration and the image builds.
- Migrations are hand-written; pass bare constraint names (the naming convention adds the prefix) and
  check them with `\d` after writing one (IB-02).
- No float arithmetic on money, no secrets in the repository, no real card numbers in test data.
- A change to the API regenerates `docs/API.md` and the dashboard's types (`make api-types`); tests fail
  if either is stale.

## Licence

Copyright (c) 2026 Ukashatu Abdullahi. All rights reserved; see [LICENSE](LICENSE).

## Documentation

| Document | Contents |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | System design, data flow, module map |
| [docs/DATABASE.md](docs/DATABASE.md) | Schema, partitioning, money and time handling |
| [docs/MATCHING_ENGINE.md](docs/MATCHING_ENGINE.md) | Stage order, scoring, groups, claims |
| [docs/EXCEPTIONS.md](docs/EXCEPTIONS.md) | 19-category taxonomy, routing, auto-resolution, SLAs |
| [docs/AUDIT.md](docs/AUDIT.md) | Hash chain, canonical serialisation, verification, anchors |
| [docs/SECURITY.md](docs/SECURITY.md) | RBAC, PAN masking, upload controls, what the deployer must add |
| [docs/PERFORMANCE.md](docs/PERFORMANCE.md) | Targets versus measured results |
| [docs/TESTING.md](docs/TESTING.md) | Test strategy and the golden dataset |
| [docs/API.md](docs/API.md) | Endpoint reference (generated) |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | Running, recovery, maintenance |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Docker setup, environment variables, migrations, health checks |
| [docs/SIMULATION.md](docs/SIMULATION.md) | ReconOps: the Finance Ops Review, XP, badges and scenario scripts |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Index of decisions |
| [docs/ENGINEERING_LOG.md](docs/ENGINEERING_LOG.md) | Specification errors (AE), bugs (IB), decisions (DD) |
| [frontend/README.md](frontend/README.md) | The web dashboard: views, design, security model |
