"""
Verdict API — FastAPI server for the dashboard.

Endpoints:
    GET  /suites              list all suite names in the database
    GET  /runs                list recent runs (optionally filtered by suite)
    GET  /runs/{run_id}       get a single run with all test case results
    GET  /scores/{suite}      score history per test case for a suite
    GET  /regressions/{suite} compare last two runs of a suite
    GET  /health              health check

Run with:
    verdict serve
    or
    uvicorn api:app --reload --port 8080
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional

from store.database import (
    init_db,
    list_runs,
    get_run,
    get_results_for_run,
    get_score_history,
    compare_runs,
)
from store.database import _connect

app = FastAPI(title="Verdict", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup():
    init_db()


# ── Health ────────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok", "service": "Verdict"}


# ── Suites ────────────────────────────────────────────────────────────────────

@app.get("/suites")
async def get_suites():
    """List all suite names that have at least one run."""
    conn = _connect()
    rows = conn.execute(
        "SELECT DISTINCT suite FROM runs ORDER BY suite"
    ).fetchall()
    conn.close()
    return {"suites": [r["suite"] for r in rows]}


# ── Runs ──────────────────────────────────────────────────────────────────────

@app.get("/runs")
async def get_runs(
    suite: Optional[str] = Query(None),
    limit: int           = Query(20, ge=1, le=100),
):
    """List recent runs optionally filtered by suite."""
    runs = list_runs(suite=suite, limit=limit)
    return {
        "runs": [
            {
                "run_id":       r.run_id,
                "suite":        r.suite,
                "target":       r.target,
                "timestamp":    r.timestamp,
                "total_cases":  r.total_cases,
                "passed_cases": r.passed_cases,
                "failed_cases": r.failed_cases,
                "mean_score":   round(r.mean_score, 4),
                "pass_rate":    round(r.pass_rate, 4),
                "min_score":    round(r.min_score, 4),
                "max_score":    round(r.max_score, 4),
                "total_tokens": r.total_tokens,
                "duration_ms":  r.duration_ms,
                "notes":        r.notes,
            }
            for r in runs
        ]
    }


@app.get("/runs/{run_id}")
async def get_run_detail(run_id: str):
    """Get a single run with all test case results."""
    summary = get_run(run_id)
    if not summary:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")

    results = get_results_for_run(run_id)

    return {
        "run_id":       summary.run_id,
        "suite":        summary.suite,
        "target":       summary.target,
        "timestamp":    summary.timestamp,
        "mean_score":   round(summary.mean_score, 4),
        "pass_rate":    round(summary.pass_rate, 4),
        "total_cases":  summary.total_cases,
        "passed_cases": summary.passed_cases,
        "failed_cases": summary.failed_cases,
        "total_tokens": summary.total_tokens,
        "duration_ms":  summary.duration_ms,
        "results":      results,
    }


# ── Score history ─────────────────────────────────────────────────────────────

@app.get("/scores/{suite}")
async def get_scores(
    suite: str,
    limit: int = Query(20, ge=1, le=100),
):
    """
    Score history for all test cases in a suite.
    Used to render the trend chart in the dashboard.
    """
    conn = _connect()
    case_ids = conn.execute("""
        SELECT DISTINCT test_case_id
        FROM eval_scores
        WHERE run_id IN (SELECT run_id FROM runs WHERE suite = ?)
        ORDER BY test_case_id
    """, (suite,)).fetchall()
    conn.close()

    history = {}
    for row in case_ids:
        case_id = row["test_case_id"]
        history[case_id] = get_score_history(suite, case_id, limit=limit)

    # also get suite-level score trend
    runs = list_runs(suite=suite, limit=limit)
    suite_trend = [
        {
            "run_id":    r.run_id,
            "timestamp": r.timestamp,
            "score":     round(r.mean_score, 4),
            "pass_rate": round(r.pass_rate, 4),
            "target":    r.target,
        }
        for r in reversed(runs)   # oldest first for charts
    ]

    return {
        "suite":       suite,
        "suite_trend": suite_trend,
        "cases":       history,
    }


# ── Regression ────────────────────────────────────────────────────────────────

@app.get("/regressions/{suite}")
async def get_regression(suite: str):
    """Compare the last two runs of a suite."""
    runs = list_runs(suite=suite, limit=2)
    if len(runs) < 2:
        return {"has_regression": False, "message": "Need at least 2 runs to compare"}

    report = compare_runs(runs[1].run_id, runs[0].run_id)
    if not report:
        return {"has_regression": False, "message": "Could not compare runs"}

    return {
        "has_regression": report.is_regression,
        "run_a":          report.run_a,
        "run_b":          report.run_b,
        "score_delta":    round(report.score_delta, 4),
        "regressions":    report.regressions,
        "improvements":   report.improvements,
        "stable":         report.stable,
    }


# ── Stats ─────────────────────────────────────────────────────────────────────

@app.get("/stats")
async def get_stats():
    """Overall stats across all suites — used for the dashboard header."""
    conn = _connect()
    total_runs = conn.execute("SELECT COUNT(*) as n FROM runs").fetchone()["n"]
    total_cases = conn.execute("SELECT SUM(total_cases) as n FROM runs").fetchone()["n"] or 0
    total_tokens = conn.execute("SELECT SUM(total_tokens) as n FROM runs").fetchone()["n"] or 0
    suites = conn.execute("SELECT COUNT(DISTINCT suite) as n FROM runs").fetchone()["n"]
    conn.close()

    return {
        "total_runs":   total_runs,
        "total_cases":  total_cases,
        "total_tokens": total_tokens,
        "suites":       suites,
    }