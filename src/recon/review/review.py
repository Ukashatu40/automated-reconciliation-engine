# src/recon/review/review.py
"""The Finance Ops Review: the engine audited the way a production review would.

It builds the deterministic sample set, runs it through the real pipeline, then scores four
things with the specification's weights: accuracy (40%), speed (20%), auditability (25%) and
resilience (15%). It also tallies the experience points and badges that can be measured from a
run (B2).

Everything here is computed from the data the run produced; nothing is asserted by hand. The
scoring formulas are deliberately simple and written down so they can be argued with."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from recon.audit.verifier import chain_head, verify_all_chains
from recon.persistence.models import (
    AuditLog,
    IngestionFile,
    NormalisedTransaction,
    ReconciliationRun,
    ReconException,
)
from recon.reporting.generator import ReportGenerator
from recon.review.probes import Probe, run_probes
from recon.runs.settings import RunSettings
from recon.samples.evaluate import evaluate
from recon.samples.generator import SampleSet
from recon.samples.loader import load_files, reconcile_all

MIN_PARTITIONED_TABLES = 2
SPEED_DEMON_RECORDS = 100_000
EXACT_RATE_FOR_XP = 0.95

WEIGHTS = {"accuracy": 0.40, "speed": 0.20, "auditability": 0.25, "resilience": 0.15}

# A6.1 expressed as rates, for the speed score.
INGEST_TARGET_PER_MINUTE = 100_000
EXACT_TARGET_PER_SECOND = 500_000 / 10  # 500,000 records in 10 s
FUZZY_TARGET_PER_SECOND = 500_000 * 0.25 / 60  # a 25% leftover pool within 60 s


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True, slots=True)
class Badge:
    name: str
    tier: str
    earned: bool
    evidence: str


@dataclass(slots=True)
class ReviewResult:
    seed: int
    scale: int
    records: int
    scenarios: int
    accuracy: dict[str, Any] = field(default_factory=dict)
    speed: dict[str, Any] = field(default_factory=dict)
    audit_checks: list[Check] = field(default_factory=list)
    probes: list[Probe] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)
    xp: dict[str, int] = field(default_factory=dict)
    badges: list[Badge] = field(default_factory=list)

    @property
    def final_score(self) -> float:
        return self.scores["final"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "scale": self.scale,
            "records": self.records,
            "scenarios": self.scenarios,
            "scores": self.scores,
            "accuracy": self.accuracy,
            "speed": self.speed,
            "auditability": [asdict(c) for c in self.audit_checks],
            "resilience": [asdict(p) for p in self.probes],
            "xp": self.xp,
            "badges": [asdict(b) for b in self.badges],
        }


def _score_accuracy(session: Session, sample: SampleSet) -> dict[str, Any]:
    manifest = sample.manifest()
    report = evaluate(session, manifest)
    failed = {d.scenario_id for d in report.deviations}
    scenarios = manifest["scenarios"]
    classified = [s for s in scenarios if s["expect_exceptions"]]
    classified_ok = [s for s in classified if s["id"] not in failed]
    planted = set(manifest["exception_categories_planted"])
    found = {c for c, n in report.exception_counts.items() if n > 0}
    return {
        "scenarios": len(scenarios),
        "scenarios_correct": len(scenarios) - len(failed),
        "match_and_exception_accuracy": report.accuracy(),
        "exception_scenarios": len(classified),
        "exception_scenarios_correct": len(classified_ok),
        "categories_planted": len(planted),
        "categories_detected": len(planted & found),
        "category_recall": len(planted & found) / len(planted) if planted else 1.0,
        "by_kind": report.by_kind,
        "deviations": [str(d) for d in report.deviations],
    }


def _score_speed(
    records: int, ingest_seconds: float, runs: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    pool = sum(
        int(m.get("internal_pool", 0)) + int(m.get("external_pool", 0)) for m in runs.values()
    )
    exact_matched = sum(int(m.get("exact_matched", 0)) for m in runs.values())
    exact_s = sum(float(m.get("duration_seconds", {}).get("exact", 0)) for m in runs.values())
    fuzzy_s = sum(float(m.get("duration_seconds", {}).get("fuzzy", 0)) for m in runs.values())
    leftover = max(0, pool - 2 * exact_matched)
    ingest_rate = records / max(ingest_seconds, 1e-9) * 60
    exact_rate = pool / max(exact_s, 1e-9)
    fuzzy_rate = leftover / max(fuzzy_s, 1e-9) if leftover else None
    parts = [
        min(1.0, ingest_rate / INGEST_TARGET_PER_MINUTE),
        min(1.0, exact_rate / EXACT_TARGET_PER_SECOND),
        1.0 if fuzzy_rate is None else min(1.0, fuzzy_rate / FUZZY_TARGET_PER_SECOND),
    ]
    return {
        "ingest_records_per_minute": round(ingest_rate),
        "ingest_target_per_minute": INGEST_TARGET_PER_MINUTE,
        "exact_records_per_second": round(exact_rate),
        "exact_target_per_second": round(EXACT_TARGET_PER_SECOND),
        "fuzzy_records_per_second": None if fuzzy_rate is None else round(fuzzy_rate),
        "fuzzy_target_per_second": round(FUZZY_TARGET_PER_SECOND),
        "score": sum(parts) / len(parts),
        "note": "Rates measured on this run's data volume; small volumes inflate per-record costs.",
    }


def _audit_checks(session: Session, settings: RunSettings, now: datetime) -> list[Check]:
    checks: list[Check] = []
    results = verify_all_chains(session)
    bad = [c for c, r in results.items() if not r.ok]
    checks.append(
        Check(
            "Hash chains verify",
            not bad,
            f"{len(results)} chains" + (f", failed: {bad}" if bad else ""),
        )
    )
    heads = [chain_head(session, c) for c in results]
    checks.append(
        Check("Every chain has an anchor", all(heads), "heads can be exported and checked later")
    )

    def count(action: str) -> int:
        return (
            session.scalar(
                select(func.count()).select_from(AuditLog).where(AuditLog.action_type == action)
            )
            or 0
        )

    files = session.scalar(select(func.count()).select_from(IngestionFile)) or 0
    checks.append(
        Check(
            "Every file ingested is audited",
            count("INGEST") == files,
            f"{count('INGEST')} entries for {files} files",
        )
    )
    exceptions = session.scalar(select(func.count()).select_from(ReconException)) or 0
    checks.append(
        Check(
            "Every exception creation is audited",
            count("EXCEPTION_CREATE") >= exceptions,
            f"{count('EXCEPTION_CREATE')} entries for {exceptions} exceptions",
        )
    )
    runs = session.scalar(select(func.count()).select_from(ReconciliationRun)) or 0
    audited_runs = (
        session.scalar(
            text(
                "SELECT count(DISTINCT affected_records->>'run_id') FROM audit.audit_log "
                "WHERE action_type = 'RUN_STATE_CHANGE'"
            )
        )
        or 0
    )
    checks.append(
        Check(
            "Every run's state changes are audited",
            audited_runs == runs,
            f"{audited_runs} of {runs} runs",
        )
    )
    first, last = session.execute(
        select(func.min(NormalisedTransaction.txn_date), func.max(NormalisedTransaction.txn_date))
    ).one()
    report = ReportGenerator(session, settings.banks, now).audit_compliance(first, last)
    checks.append(
        Check(
            "Audit compliance report passes",
            report.verdict == "PASS",
            "; ".join(str(r[0]) for r in report.tables[-1].rows) or "no findings",
        )
    )
    return checks


def _badges(result: ReviewResult, session: Session, files_parsed: set[str]) -> list[Badge]:
    acc, speed = result.accuracy, result.speed
    audit_ok = all(c.passed for c in result.audit_checks)
    partitioned = session.scalar(text("SELECT count(*) FROM pg_partitioned_table")) or 0
    return [
        Badge("First Parse", "Bronze", result.records > 0, f"{result.records} records parsed"),
        Badge(
            "First Match",
            "Bronze",
            acc["by_kind"].get("exact", {}).get("ok", 0) > 0,
            "exact matches made",
        ),
        Badge(
            "Exception Spotter",
            "Bronze",
            acc["categories_detected"] > 0,
            f"{acc['categories_detected']} categories detected",
        ),
        Badge(
            "Format Whisperer",
            "Bronze",
            {"CSV", "MT940", "CAMT053"} <= files_parsed,
            "every supported format parsed: " + ", ".join(sorted(files_parsed)),
        ),
        Badge("Audit Trail Complete", "Silver", audit_ok, "every audit check passed"),
        Badge(
            "Fuzzy Logic Master",
            "Silver",
            all(
                acc["by_kind"].get(k, {"ok": 0, "total": 0})["ok"]
                == acc["by_kind"].get(k, {"total": 0})["total"]
                for k in ("fuzzy_auto", "fuzzy_review")
            )
            and "fuzzy_auto" in acc["by_kind"],
            "every planted fuzzy case routed correctly",
        ),
        Badge(
            "Zero Exception Leak",
            "Gold",
            acc["exception_scenarios_correct"] == acc["exception_scenarios"]
            and acc["category_recall"] == 1.0,
            f"{acc['exception_scenarios_correct']} of {acc['exception_scenarios']} "
            "planted exceptions caught",
        ),
        Badge(
            "Database Architect",
            "Gold",
            partitioned >= MIN_PARTITIONED_TABLES,
            f"{partitioned} partitioned tables",
        ),
        Badge(
            "Speed Demon",
            "Silver",
            result.records >= SPEED_DEMON_RECORDS
            and speed["ingest_records_per_minute"] >= INGEST_TARGET_PER_MINUTE,
            (
                "needs a run of 100,000 records or more"
                if result.records < SPEED_DEMON_RECORDS
                else "ingestion at the required rate"
            ),
        ),
    ]


def _xp(result: ReviewResult) -> dict[str, int]:
    """The XP that a single run can measure (B2.1), capped per day as in the table. Quality,
    process, DevOps and documentation XP come from outside a run (CI, review, docs)."""
    acc = result.accuracy
    exact = acc["by_kind"].get("exact", {"ok": 0, "total": 0})
    exact_rate = exact["ok"] / exact["total"] if exact["total"] else 0
    return {
        "ingestion": min(200, 50 * (result.records // 1000)),
        "matching": 100 if exact_rate > EXACT_RATE_FOR_XP else 0,
        "exception_handling": min(250, 25 * acc["exception_scenarios_correct"]),
    }


def run_review(
    session: Session, sample: SampleSet, settings: RunSettings, *, seed: int, scale: int
) -> ReviewResult:
    now = sample.as_of
    started = time.perf_counter()
    summary = load_files(session, sample, settings, now, "system:review")
    ingest_seconds = time.perf_counter() - started
    runs = reconcile_all(session, settings, now, sorted(settings.banks), "system:review")

    result = ReviewResult(
        seed=seed, scale=scale, records=summary.records, scenarios=len(sample.scenarios)
    )
    result.accuracy = _score_accuracy(session, sample)
    result.speed = _score_speed(summary.records, ingest_seconds, runs)
    result.audit_checks = _audit_checks(session, settings, now)
    result.probes = run_probes(session, settings, sample, now)

    audit_score = sum(c.passed for c in result.audit_checks) / len(result.audit_checks)
    resilience = sum(p.passed for p in result.probes) / len(result.probes)
    result.scores = {
        "accuracy": result.accuracy["match_and_exception_accuracy"],
        "speed": result.speed["score"],
        "auditability": audit_score,
        "resilience": resilience,
    }
    result.scores["final"] = sum(result.scores[k] * w for k, w in WEIGHTS.items())
    result.xp = _xp(result)
    result.badges = _badges(result, session, {f.format_type for f in sample.files})
    return result


def render_text(result: ReviewResult) -> str:
    s, acc, speed = result.scores, result.accuracy, result.speed
    lines = [
        "FINANCE OPS REVIEW",
        f"{result.records:,} records, {result.scenarios} planted scenarios "
        f"(seed {result.seed}, scale {result.scale})",
        "",
        f"Final score {s['final'] * 100:5.1f} / 100",
        *(
            f"  {name:<13} {s[name] * 100:5.1f}  (weight {int(w * 100)}%)"
            for name, w in WEIGHTS.items()
        ),
        "",
        "Accuracy",
        f"  {acc['scenarios_correct']} of {acc['scenarios']} planted scenarios resolved correctly",
        f"  {acc['categories_detected']} of {acc['categories_planted']} exception categories found",
        *(f"  DEVIATION {d}" for d in acc["deviations"]),
        "Speed",
        f"  ingestion {speed['ingest_records_per_minute']:,}/min "
        f"(target {speed['ingest_target_per_minute']:,})",
        f"  exact matching {speed['exact_records_per_second']:,}/s "
        f"(target {speed['exact_target_per_second']:,})",
        "Auditability",
        *(
            f"  [{'pass' if c.passed else 'FAIL'}] {c.name}: {c.detail}"
            for c in result.audit_checks
        ),
        "Resilience",
        *(f"  [{'pass' if p.passed else 'FAIL'}] {p.name}: {p.detail}" for p in result.probes),
        "",
        "Measurable XP: "
        + ", ".join(f"{k} {v}" for k, v in result.xp.items())
        + f" (total {sum(result.xp.values())})",
        "Badges earned: " + (", ".join(b.name for b in result.badges if b.earned) or "none"),
    ]
    return "\n".join(lines)
