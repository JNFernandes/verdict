"""
SQLite store for Verdict.

Stores:
    runs        one row per suite run — summary stats
    results     one row per test case result within a run
    scores      individual metric scores per evaluator per result

Schema is created automatically on first use.
No ORM — plain sqlite3 for simplicity and zero dependencies.
"""

import sqlite3
import json
import uuid
from pathlib import Path
from datetime import datetime
from typing import Optional

from core.models import RunSummary, RunResult, EvalResult, RegressionReport

DB_PATH = Path(".verdict.db")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(path: Path = DB_PATH) -> None:
    """Create tables if they don't exist."""
    global DB_PATH
    DB_PATH = path

    conn = _connect()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS runs (
            run_id        TEXT PRIMARY KEY,
            suite         TEXT NOT NULL,
            target        TEXT NOT NULL,
            timestamp     TEXT NOT NULL,
            total_cases   INTEGER NOT NULL,
            passed_cases  INTEGER NOT NULL,
            failed_cases  INTEGER NOT NULL,
            mean_score    REAL NOT NULL,
            pass_rate     REAL NOT NULL,
            min_score     REAL NOT NULL,
            max_score     REAL NOT NULL,
            total_tokens  INTEGER NOT NULL DEFAULT 0,
            duration_ms   INTEGER NOT NULL DEFAULT 0,
            notes         TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS results (
            id            TEXT PRIMARY KEY,
            run_id        TEXT NOT NULL REFERENCES runs(run_id),
            test_case_id  TEXT NOT NULL,
            suite         TEXT NOT NULL,
            final_score   REAL NOT NULL,
            passed        INTEGER NOT NULL,
            error         TEXT,
            duration_ms   INTEGER NOT NULL DEFAULT 0,
            agent_output  TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS eval_scores (
            id            TEXT PRIMARY KEY,
            result_id     TEXT NOT NULL REFERENCES results(id),
            run_id        TEXT NOT NULL,
            test_case_id  TEXT NOT NULL,
            evaluator     TEXT NOT NULL,
            score         REAL NOT NULL,
            passed        INTEGER NOT NULL,
            metrics       TEXT NOT NULL DEFAULT '{}',
            reasoning     TEXT NOT NULL DEFAULT '',
            duration_ms   INTEGER NOT NULL DEFAULT 0
        );
    """)
    conn.commit()
    conn.close()


# ── Save ──────────────────────────────────────────────────────────────────────

def save_run(summary: RunSummary) -> None:
    """Save a RunSummary to the runs table."""
    conn = _connect()
    conn.execute("""
        INSERT OR REPLACE INTO runs
        (run_id, suite, target, timestamp, total_cases, passed_cases,
         failed_cases, mean_score, pass_rate, min_score, max_score,
         total_tokens, duration_ms, notes)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        summary.run_id, summary.suite, summary.target, summary.timestamp,
        summary.total_cases, summary.passed_cases, summary.failed_cases,
        summary.mean_score, summary.pass_rate, summary.min_score,
        summary.max_score, summary.total_tokens, summary.duration_ms,
        summary.notes,
    ))
    conn.commit()
    conn.close()


def save_results(results: list[RunResult]) -> None:
    """Save a list of RunResults and their EvalResults."""
    conn = _connect()
    for r in results:
        result_id = str(uuid.uuid4())
        conn.execute("""
            INSERT INTO results
            (id, run_id, test_case_id, suite, final_score, passed, error,
             duration_ms, agent_output)
            VALUES (?,?,?,?,?,?,?,?,?)
        """, (
            result_id, r.run_id, r.test_case_id, r.suite,
            r.final_score, int(r.passed), r.error,
            r.duration_ms, json.dumps(r.agent_output, default=str),
        ))
        for e in r.eval_results:
            conn.execute("""
                INSERT INTO eval_scores
                (id, result_id, run_id, test_case_id, evaluator, score,
                 passed, metrics, reasoning, duration_ms)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (
                str(uuid.uuid4()), result_id, r.run_id, r.test_case_id,
                e.evaluator, e.score, int(e.passed),
                json.dumps(e.metrics), e.reasoning, e.duration_ms,
            ))
    conn.commit()
    conn.close()


# ── Load ──────────────────────────────────────────────────────────────────────

def get_run(run_id: str) -> Optional[RunSummary]:
    """Load a single run by ID."""
    conn = _connect()
    row = conn.execute(
        "SELECT * FROM runs WHERE run_id = ?", (run_id,)
    ).fetchone()
    conn.close()
    if not row:
        return None
    return _row_to_summary(row)


def list_runs(suite: Optional[str] = None, limit: int = 20) -> list[RunSummary]:
    """List recent runs, optionally filtered by suite."""
    conn = _connect()
    if suite:
        rows = conn.execute(
            "SELECT * FROM runs WHERE suite = ? ORDER BY timestamp DESC LIMIT ?",
            (suite, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM runs ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
    conn.close()
    return [_row_to_summary(r) for r in rows]


def get_results_for_run(run_id: str) -> list[dict]:
    """Load all test case results for a run, with their eval scores."""
    conn = _connect()
    results = conn.execute(
        "SELECT * FROM results WHERE run_id = ? ORDER BY test_case_id",
        (run_id,)
    ).fetchall()

    output = []
    for r in results:
        scores = conn.execute(
            "SELECT * FROM eval_scores WHERE result_id = ?", (r["id"],)
        ).fetchall()
        output.append({
            "test_case_id": r["test_case_id"],
            "final_score":  r["final_score"],
            "passed":       bool(r["passed"]),
            "error":        r["error"],
            "duration_ms":  r["duration_ms"],
            "eval_scores": [
                {
                    "evaluator": s["evaluator"],
                    "score":     s["score"],
                    "passed":    bool(s["passed"]),
                    "metrics":   json.loads(s["metrics"]),
                    "reasoning": s["reasoning"],
                }
                for s in scores
            ],
        })

    conn.close()
    return output


def get_score_history(suite: str, test_case_id: str, limit: int = 20) -> list[dict]:
    """
    Get score history for a specific test case across runs.
    Used by the dashboard to show trends per test case.
    """
    conn = _connect()
    rows = conn.execute("""
        SELECT e.score, e.passed, r.timestamp, r.run_id
        FROM eval_scores e
        JOIN runs r ON e.run_id = r.run_id
        WHERE r.suite = ? AND e.test_case_id = ?
        ORDER BY r.timestamp DESC
        LIMIT ?
    """, (suite, test_case_id, limit)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── Regression ────────────────────────────────────────────────────────────────

def compare_runs(run_id_a: str, run_id_b: str) -> Optional[RegressionReport]:
    """
    Compare two runs of the same suite.
    Returns a RegressionReport showing what got better/worse/stable.
    """
    run_a = get_run(run_id_a)
    run_b = get_run(run_id_b)

    if not run_a or not run_b:
        return None

    results_a = {r["test_case_id"]: r for r in get_results_for_run(run_id_a)}
    results_b = {r["test_case_id"]: r for r in get_results_for_run(run_id_b)}

    regressions  = []
    improvements = []
    stable       = []

    for case_id in set(results_a) | set(results_b):
        a = results_a.get(case_id)
        b = results_b.get(case_id)

        if not a or not b:
            continue

        delta = b["final_score"] - a["final_score"]
        entry = {
            "test_case_id": case_id,
            "score_a":      a["final_score"],
            "score_b":      b["final_score"],
            "delta":        delta,
        }

        if delta < -RegressionReport.REGRESSION_THRESHOLD:
            regressions.append(entry)
        elif delta > RegressionReport.REGRESSION_THRESHOLD:
            improvements.append(entry)
        else:
            stable.append(entry)

    score_delta = run_b.mean_score - run_a.mean_score

    return RegressionReport(
        run_a         = run_id_a,
        run_b         = run_id_b,
        suite         = run_a.suite,
        score_delta   = score_delta,
        is_regression = score_delta < -RegressionReport.REGRESSION_THRESHOLD,
        regressions   = sorted(regressions,  key=lambda x: x["delta"]),
        improvements  = sorted(improvements, key=lambda x: x["delta"], reverse=True),
        stable        = stable,
    )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _row_to_summary(row: sqlite3.Row) -> RunSummary:
    return RunSummary(
        run_id       = row["run_id"],
        suite        = row["suite"],
        target       = row["target"],
        timestamp    = row["timestamp"],
        total_cases  = row["total_cases"],
        passed_cases = row["passed_cases"],
        failed_cases = row["failed_cases"],
        mean_score   = row["mean_score"],
        pass_rate    = row["pass_rate"],
        min_score    = row["min_score"],
        max_score    = row["max_score"],
        total_tokens = row["total_tokens"],
        duration_ms  = row["duration_ms"],
        notes        = row["notes"] or "",
    )


def generate_run_id() -> str:
    """Generate a short readable run ID."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    uid = str(uuid.uuid4())[:4]
    return f"run_{ts}_{uid}"