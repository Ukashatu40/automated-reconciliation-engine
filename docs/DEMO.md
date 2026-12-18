# Demo walkthrough

A seven-minute tour that shows the engine doing what the specification asks for, in the order
a reviewer would want to see it. Screenshots of every view are in [`docs/demo/`](demo/). No video is
included; the script below is written to be read aloud while recording one.

## Set up (once, a few minutes)

```bash
cp .env.example .env                    # then change POSTGRES_PASSWORD
make demo                               # starts everything; ends by printing three API keys
open http://localhost:8080              # paste the admin key
```

Run `make demo-fresh` shortly before showing it: the deadlines in the data are real and keep running.

## The tour

| Minutes | Show | Say |
| --- | --- | --- |
| 0:00 | **Overview** (`01-overview-light.png`) | Seven banks, six weeks of synthetic data. It opens with what needs doing now: how many exceptions are past or near their deadline, the value at risk, the next six by name and the banks not yet settled. Below, the hundred strokes are the match rate: solid where matched, dashed red where not |
| 1:00 | The **bank grid** and categories (`02-overview-banks.png`) | Teal is healthy, red needs attention. HDFC and ICICI are the problem banks in this data. Every row and bar is a link into the filtered exception list |
| 1:45 | **Exceptions**, open one (`03-exception-pair.png`) | The open work, nearest deadline first; search by reference, or tick several and assign them at once. The ledger entry and the bank entry side by side; the amount that differs is underlined. The engine's reasoning, the suggested next step, a live SLA countdown and the full history. Resolve it: the note goes into the audit trail under your key's name |
| 3:00 | **Match review** (`04-match-review.png`) | Pairs the engine will not settle alone, both records side by side, with what differs in the title. Use the keyboard: `Y` confirms, `N` rejects and asks why; a rejected pair is never proposed again |
| 3:30 | **Audit trail** (`05-audit-diff.png`) | Every change, hash-chained. Expand one for the before and after. Press "Verify the trail": every chain re-hashed and checked |
| 4:15 | **Files** and **Runs** (`06-files.png`, `07-runs.png`) | What was read, how many rows were unreadable, the SHA-256; per-stage timings of each run |
| 5:00 | A **format change**, live | Edit a header in a copy of `hdfc_settlement_*.csv`, upload it: the engine refuses it with a `FORMAT_CHANGE_DETECTED` alert and stores nothing (B4.1). Upload the same good file twice: the second is refused as a duplicate (B4.4) |
| 5:45 | The **Finance Ops Review** | `make review SCALE=100`: accuracy, speed, auditability and resilience scored with the specification's weights, and ten hostile-input probes (`docs/SIMULATION.md`) |
| 6:30 | **Night desk** (`09-overview-dark.png`) | The same system in the dark theme; "Hide amounts" for screen sharing. Close with `make golden`: 194 planted scenarios, all 19 exception categories, every outcome checked |

## Things to say honestly

- Exact matching of 500,000 records takes 34.6 s against a 10 s target, and fuzzy at that size 75.9 s against
  60 s; end-to-end ingestion, parsing and fuzzy at 188,000 records meet their targets (`docs/PERFORMANCE.md`).
- CAMT.053 XSD validation and RBI escrow tracking are not implemented; TLS and encryption at rest are the
  deployer's responsibility (`docs/SECURITY.md`).
- The data is synthetic and was written by the engine's author, so the golden gate is a regression test, not an
  independent accuracy measurement (`docs/TESTING.md`).
