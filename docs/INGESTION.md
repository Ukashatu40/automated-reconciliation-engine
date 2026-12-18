# Ingestion and normalisation

How a bank file becomes canonical transactions. Matching starts from the `normalised_transactions`
table this produces; nothing downstream reads a bank file directly.

## The path

1. **Upload guard** (`ingestion/upload.py`): streamed into a UUID-named file with a 50 MB cap and an
   extension allow-list; the client's filename is sanitised and kept as metadata only. The SHA-256 of the
   content (name and timestamp ignored) is checked first: identical content is refused (409), which is the
   first half of duplicate-settlement detection (B4.4).
2. **Format check** (`ingestion/format_check.py`): for a CSV the header is compared with the bank's mapped
   columns. A missing mapped column blocks the file with `FORMAT_CHANGE_DETECTED`; extra or reordered
   columns are reported as drift without blocking. Nothing has been stored yet (B4.1).
3. **Parsing** (`ingestion/parsers/`): one parser per format (below), each producing `ParsedRow`s: the
   raw fields, the mapped fields and any parse errors. A row that fails is kept as `QUARANTINED`, never
   dropped.
4. **PAN masking** (`ingestion/pan.py`): every text value of every row is scanned for card numbers (13 to 19
   digits, a known network prefix, a valid Luhn checksum) and masked to the last four digits before anything is
   stored or logged (AE-26); a `PAN_EXPOSURE` alert records that the bank sent one.
5. **Raw storage**: rows are stored exactly as read in `raw_transactions`, in batches.
6. **Normalisation** (`normalisation/`): each parsed row becomes a `CanonicalTransaction` and is stored in
   `normalised_transactions`, in batches. A row that cannot be normalised is reported, not guessed.
7. **After the file**: classification of unreadable rows (`FORMAT_ERROR`; more than 50 in one file collapse
   into one systemic exception), the anomaly scan, statement-balance reconciliation for MT940 and CAMT, and
   audit entries for the ingestion and normalisation.

Memory is bounded by `INGEST_BATCH_SIZE` (default 10,000 rows): a CSV is read as a stream, and steps 3 to 6
handle one batch at a time, so the size of the file does not decide how much memory it needs. Measured:
a 100,000-row file peaked at 301 MB of process memory against 1,293 MB before batching, and a 1.1 million
row file at 1.85 GB ([PERFORMANCE.md](PERFORMANCE.md)).

## The three formats

| Format | Parser | Notes |
| --- | --- | --- |
| CSV | `csv_parser.py`, streaming `csv.DictReader` | Columns, delimiter, encoding, date format and decimal and thousands separators come from the bank's YAML. Header collisions and ragged rows are reported per row |
| SWIFT MT940 | `mt940/` lexer and state machine | `:61:` is parsed structurally, never by a fixed offset (AE-14). The five bank deviations: a missing funds code (structural), a period decimal separator (configured), non-standard `:86:` structure (kept as narrative, never sliced by position, AE-01), extended `:61:` references (no truncation at parse time), multi-currency statements (out of scope, DD-03) |
| ISO 20022 CAMT.053 | `camt053/` on lxml | XPath with namespaces, nested `NtryDtls`/`TxDtls` handled recursively, the settlement date taken per entry (AE-02). The parser is hardened: no entity resolution, no network, no DTD (`xml_safety.py`). XSD validation (R29) is not implemented (DD-02) |

## Normalisation

`normalisation/pipeline.py` composes the steps the specification lists, per row:

- **Timestamps** (`timestamps.py`): the bank's time zone to UTC, DST aware; the original text is kept. A
  date-only value is midnight local, which is the previous UTC day for banks east of UTC (IB-01); the date the
  bank printed is kept separately as `txn_date`. A value that carries a time keeps it (IB-12).
- **Direction** (`direction.py`): `DR`/`CR` from `C`/`D`/`RC`/`RD`/`CRDT`/`DBIT` and per-bank CSV words; a
  reversal sets `is_reversal` (AE-12).
- **Currency** (`currency.py`): ISO 4217, resolved entry level first, then statement level, then the bank's
  default; the source of the value is recorded.
- **Amount** (`amounts.py`): parsed to `Decimal` with the bank's separators and held as integer minor units
  scaled by the currency's exponent (AE-17); the sign lives on direction, never on the amount (DD-01).
- **Reference and counterparty** (`reference.py`, `counterparty.py`): whitespace and punctuation stripped and
  upper-cased for the match key; counterparty names cleaned, abbreviations expanded.

## Bank configuration

One YAML per bank and version under `config/banks/`, validated against `_schema.json` and the Pydantic
models at load time. Seven banks ship: HDFC, ICICI, YES and IndusInd (CSV), Axis and SBI (MT940 and CSV; Axis uses a period
decimal separator), and Kotak (CAMT.053 and CSV). Beyond the columns, a bank carries its time zone,
business-day calendar, date-offset and amount tolerances, FX tolerance, fee schedule and expected settlement
time.

- **Hot swap**: `BankConfigRegistry` re-reads changed files without a restart; `POST /api/v1/admin/banks/reload`
  forces it. Every version loaded is stored in `bank_configurations` with its hash and audited.
- **Validation tool**: `python -m recon.cli.validate_bank_config <file> --sample <statement>` reports schema
  errors, which sample columns are missing or new, and how many sample rows map cleanly, without storing or
  activating anything (B4.1).

## Statement balances and file integrity

MT940 and CAMT statements carry opening and closing balances. They are stored in `statement_balances` and
checked against the sum of the entries, statement by statement (a CAMT.053 message may carry several); a
difference raises `BALANCE_MISMATCH` when the file is read. After a run, a bank whose statements do not balance
while its transactions reconcile raises `BALANCE_TXN_DIVERGENCE` (Case Study C5: the balance can fail while
every transaction matches). Every stored file can be re-hashed on demand
(`POST /api/v1/files/verify`); a mismatch raises `FILE_TAMPERED` (C4).

## Where to look

`tests/unit/ingestion/` (parsers, PAN masking, balances, format check, batching),
`tests/unit/normalisation/`, `tests/integration/test_ingestion_hardening.py`,
`tests/integration/test_batched_ingestion.py`, and the chaos tests in `tests/chaos/` for damaged and hostile
files.
