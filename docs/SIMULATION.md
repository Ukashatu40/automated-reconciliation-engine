# ReconOps: The Settlement Guardian

The specification offers a reference simulation and allows the builder to follow it or design their own. This
project **follows the reference framework** (same narrative, modes, XP table, badges, four scenarios
and the Finance Ops Review) and does one thing differently: the scoring is not a promise in a design
document, it is a program, `make review`, that audits the real engine and prints the result.

What exists and what is only designed is stated plainly in the next section; nothing below claims a
leaderboard service, accounts or a game front end that was not built.

## What is built and what is design

| Part of the reference | Status |
| --- | --- |
| Finance Ops Review scoring (accuracy 40%, speed 20%, auditability 25%, resilience 15%) | **Built**: `src/recon/review/`, `python -m recon.cli.review`, `make review` |
| The planted-exception dataset the review scores against | **Built**: `src/recon/samples/` (seeded; 194 scenarios at scale 1, 16,529 at scale 100; all 19 categories) |
| Resilience probes (malformed files, format change, duplicates, XXE, concurrency, outages) | **Built**: ten probes in `review/probes.py` |
| XP and badges that a run can measure | **Built**: computed by the review (below) |
| Scenario scripts B4.1 to B4.4 and the six case-study scenarios | **Built as engine features with tests**; mapped below |
| Campaign levels, Arena leaderboard, Sandbox | **Design** (below), mapped onto parts that exist (the golden data, the benchmark, the dashboard's upload and the bank-config validator) |
| Accounts, a hosted leaderboard, daily updates, peer review | **Not built**; they need a service the project does not have |

## The narrative

A fictional payment company settles 2.1 million transactions a day through seven banks (the seven banks
configured in `config/banks/`). Reconciliation takes three days, fourteen analysts, and misses 12% of
exceptions: about Rs 2.4 crore a month. The mandate is under 30 minutes, 99.5% of exceptions caught,
and real-time visibility for the CFO. The player is the Engineering Lead and has seven days.

## Modes

**Campaign (seven levels, one per day).** Each level unlocks one slice of the engine and is proven by
a dataset slice and a test, so "level cleared" is a test result, not an opinion.

| Level | Learning goal | Cleared when |
| --- | --- | --- |
| 1 Single-bank CSV | Ingest and reconcile one bank | HDFC and ICICI CSV scenarios pass in the golden data (`kind` exact, fuzzy_auto) |
| 2 MT940 | State-machine parser and the five bank deviations | Axis and SBI MT940 files parse; the MT940 unit suite passes |
| 3 CAMT.053 and many banks | lxml/XPath parser, multi-bank aggregation | Kotak CAMT files parse; seven banks reconcile in one `make review` |
| 4 Cross-currency | FX rates, INR pivot, variance | The `cross_currency` and B4.2 scenarios pass |
| 5 Split and netted | Subset-sum grouping | The five `split` and five `netted` scenarios pass |
| 6 Exceptions and escalation | 19 categories, tiers, SLA, auto-resolution | All 19 categories detected; every planted exception classified correctly |
| 7 Boss battle | Corruption, format changes, edge cases | All ten resilience probes pass |

**Arena (competitive).** Ranking uses the four review components plus a code-quality score. Accuracy,
speed and the exception-classification rate come straight from `run_review`; the code-quality score is
the CI result (ruff, `mypy --strict`, coverage floor, docs build), which is already a pass/fail gate in
`.github/workflows/ci.yml`. The **leaderboard itself is a design**: a service would store each
`finance-ops-review.json` per player per day and sort on the weighted score. The JSON the review
writes is the interface for that.

**Sandbox.** Already available without scoring: upload any file in the dashboard (`/files`), write or
change a bank configuration and check it with `python -m recon.cli.validate_bank_config <file> --sample
<statement>`, edit the weights in `config/matching/weights.yaml` and re-run, generate your own data
with `python -m recon.cli.golden --write-files out --scale 50 --seed N`.

## The Finance Ops Review (B3)

```bash
make migrate-test
export TEST_DATABASE_URL="postgresql+psycopg://recon_app:<password>@localhost:5432/recon_test"
make review SCALE=100          # about 80 seconds; writes nothing to the database
python -m recon.cli.review --scale 100 --json review.json
```

It builds the seeded dataset, ingests it through the real pipeline, runs a full reconciliation per
bank, then scores:

| Component | Weight | How it is scored |
| --- | --- | --- |
| Accuracy | 40% | The share of planted scenarios whose outcome is exactly what the manifest says: the match type or review status of their transactions **and** the set of exception categories attached to them. Also reported: categories detected out of those planted |
| Speed | 20% | The mean of three ratios, each capped at 1: ingestion rate over 100,000 records a minute; exact-stage rate over 50,000 a second (the A6.1 target of 500,000 in 10 s); fuzzy-stage rate over 2,083 a second (a quarter of 500,000 within 60 s) |
| Auditability | 25% | The share of six checks that pass: every hash chain verifies; every chain has an exportable anchor; every ingested file has an audit entry; every exception creation has one; every run's state changes are audited; the audit-compliance report's verdict is PASS |
| Resilience | 15% | The share of ten probes that pass (below) |

Each probe runs in a savepoint that is always undone and passes only if the engine **refuses or
contains** the problem **and** leaves nothing half-written: a file cut off mid-row, invalid UTF-8,
binary garbage, a renamed column (B4.1), the same content sent twice (B4.4), an XML external entity,
a billion-laughs document, two concurrent runs for one bank, a database error mid-transaction, and
Redis unreachable (the simulated network interruption).

### The recorded result

Scale 100 (33,101 records, 16,529 planted scenarios), one run on the development laptop
([`review/finance-ops-review.json`](review/finance-ops-review.json)):

| Component | Score | What it says |
| --- | --- | --- |
| Accuracy | 100.0 | All 16,529 scenarios resolved as planted; 19 of 19 categories detected |
| Speed | 45.3 | Ingestion 99,438 records/min (target 100,000); exact 3,436/s (target 50,000); fuzzy 617/s (target 2,083) |
| Auditability | 100.0 | All six checks pass |
| Resilience | 100.0 | All ten probes pass |
| **Final** | **89.1** | |

The speed figure deserves a caveat in both directions. It is measured on 33,000 records, where each
per-bank run pays fixed costs (statistics refresh, set-up) that a 500,000-record run amortises, so it
understates the large-run rates; the large-run measurements are in [PERFORMANCE.md](PERFORMANCE.md)
(exact matching 34.6 s for 498,200 records against a target of 10 s, which is a real miss). The score
is a regression signal and a way to compare runs, not a certification.

### What the review found while it was being built

Running the same planted scenarios at 20 and 100 times the data exposed a defect that the 1x golden
set could not: **seven review-band pairs were lost at volume** (IB-18). Reference blocking returned
every reference in a bank (they share a six-character prefix), and the candidate cap kept "the first
50" in insertion order, so a bank holding more than 50 similar references dropped the true
counterpart. Candidates are now ranked before the cap (nearest amounts from the amount-led block,
most similar references from the rest), with regression tests at unit level and a golden test at 20x.
The same runs showed that a bank batch of more than 50 exceptions is escalated as a systemic failure
(A4.2) and a trivial fee adjustment in it is not auto-resolved; that is the specified behaviour, and
the evaluator now records it as a note instead of a deviation.

## XP and badges

The XP table (B2.1) is capped per day. A run can measure four of its lines; the others come from
outside a run and are listed with where the evidence lives.

| Action | XP (cap/day) | Measured by |
| --- | --- | --- |
| Parse 1,000 records without error | 50 (200) | The review: 33,101 records parsed, capped at 200 |
| More than 95% exact match rate | 100 (300) | The review: every planted exact scenario matched |
| Correctly classify an exception | 25 (250) | The review: 250 (capped) from 16 category scenarios plus the review-band pairs |
| Resolve an exception within SLA | 40 (200) | The auto-resolver and the SLA scanner write the events; counting them per player needs the hosted service |
| Unit test with more than 90% coverage for a module | 75 (225) | CI coverage report (95% overall) |
| Daily code review checklist | 30 (30) | Process: not measurable by the engine |
| Deploy without breaking tests | 50 (100) | CI |
| Document an API endpoint with examples | 20 (100) | `docs/API.md` is generated from the schema and checked in CI |

The twenty badges: the review computes nine from a run; the rest are evidenced elsewhere.

| Tier | Badge | Status |
| --- | --- | --- |
| Bronze | First Parse, First Match, Exception Spotter, Format Whisperer | **Computed** by the review |
| Bronze | Bug Hunter | Evidence: the golden gate found IB-12, IB-14, IB-15 and IB-18 |
| Silver | Audit Trail Complete, Fuzzy Logic Master | **Computed** |
| Silver | Speed Demon (100,000 records in under 60 s) | Computed when a run has 100,000 records; **not earned** at scale 100. The end-to-end ingestion measurement (118,000 records/min) is in PERFORMANCE.md |
| Silver | Rule Engineer (10+ matching rules) | Not earned as worded: the engine has two configurable rule stages, a date-offset rule and an amount-tolerance rule, plus the group, cross-currency and fuzzy strategies |
| Silver | API Architect | Evidence: `docs/API.md`, 54 documented routes |
| Gold | Zero Exception Leak, Database Architect | **Computed** |
| Gold | Performance Optimiser (beat the benchmark by 50%) | Evidence: fuzzy at 20,000 entities 32.8 s to 2.9 s; ingestion 27,000 to 118,000 records/min |
| Gold | Security Guardian (RBAC on every endpoint) | Evidence: the route-protection test and `tests/security/` |
| Gold | Test Coverage Champion (above 85%) | Evidence: 95% |
| Platinum | Production Ready, Full Pipeline | Evidence: the integration suite; the dashboard on top of the full pipeline |
| Platinum | Code Reviewer (review another student's code) | Not applicable to a solo build |
| Diamond | Innovation Award | Candidate: ranked candidate blocking and the set-based exact stage; a claim, not an award |
| Diamond | Perfect Score (100% on the Finance Ops Review) | **Not earned**: speed is 45.3 |

## Scenario scripts

| Scenario | What the engine does | Evidence |
| --- | --- | --- |
| **B4.1 The Midnight Format Change** | Compares each file's header to the bank's mapped columns, blocks the file and raises `FORMAT_CHANGE_DETECTED`; configurations are versioned and hot-swapped without a restart; `validate_bank_config` checks a new mapping against a sample statement | `tests/integration/test_ingestion_hardening.py`, `tests/unit/config/test_hot_swap.py`, `tests/unit/config/test_validation_tool.py`, the review's "Format change" probe |
| **B4.2 The Cross-Border Netting Puzzle** | Finds the linked set of INR entries summing to the single GBP credit (subset-sum), converts each leg at the rate for its own booking date, compares with the bank's tolerance (1.5%) and writes the INR sum, the GBP amount, the rate and the variance into the match rationale and the audit entry. The specification's figures do not reconcile (AE-32), so both the corrected and the as-written case are planted | `tests/integration/test_group_matching.py`, `test_cross_currency_and_fx.py`, golden scenarios `netted_cross_currency` and `fx_variance_as_written` |
| **B4.3 The Reconciliation Debt Crisis** | Newest day first, banks in parallel, a FAST (exact only) pass, a queued FULL run per bank in the background, and the Reconciliation Recovery Report | `tests/integration/test_backlog_and_manual.py`, `GET /api/v1/reports/recovery` |
| **B4.4 The Duplicate Settlement Detection** | SHA-256 of file content (name and timestamp ignored) rejects a repeated file; the settlement-uniqueness check flags a new file whose references mostly appeared before; a match rate above 99.5% raises `SUSPICIOUS_MATCH_RATE` | `tests/integration/test_anomaly_service.py`, the review's "Duplicate settlement file" probe |

## Case-study scenarios

| Case | Scenario | Trigger | Engine response |
| --- | --- | --- | --- |
| C1 Paytm | The Exception Avalanche | Backlog above 10,000 | Reconcile-on-upload (incremental mode), the exception-rate alert above 5%, the `EXCEPTION_BACKLOG` alert at 10,000 open exceptions, the systemic escalation above 50 per batch |
| C2 Citibank | The Whale Transaction | One amount above 100 times the mean | `AMOUNT_DEVIATION` alert (3 sigma, and a 100x whale rule) from rolling per-counterparty statistics |
| C3 NPCI | The Penny Drift | Cumulative rounding above Rs 1 lakh | All money is `Decimal` or integer minor units with explicit rounding (`Money`); the ambient `decimal` context is banned by the linter; floats are rejected in audit payloads |
| C4 Wirecard | The Phantom Settlement | File hash fails verification | `POST /files/verify` re-hashes stored files; a mismatch raises `FILE_TAMPERED` |
| C5 Yes Bank | The Frozen Funds | Balance reconciliation fails, transactions pass | MT940 and CAMT balances are checked against each statement's own entries (`BALANCE_MISMATCH`); a bank whose balances fail while its transactions reconcile raises `BALANCE_TXN_DIVERGENCE` (dual-layer reconciliation) |
| C6 Target | The Silent Leak | Data-volume anomaly | `DATA_VOLUME` alert (3 times the bank's norm) and PAN masking at the ingestion boundary |

## Where the code is

`src/recon/review/review.py` (scoring, XP, badges), `probes.py` (resilience), `cli/review.py` (the
command), `samples/` (the planted data and the evaluator), `tests/unit/review/` and
`tests/golden/test_finance_ops_review.py` (the review is itself regression-tested: on the golden data
it must score accuracy, auditability and resilience at 100%).
