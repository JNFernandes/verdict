"""
CI gate — turns run results into a pass/fail decision and a report.

Checks (each only when its option is given):
    fail_under          overall pass rate (all suites, unweighted) must be >= value (0–1)
    fail_on_regression  overall pass rate may drop at most N percentage points vs a baseline
    require_tags        every case with one of these tags must pass, whatever the average

Exit codes used by the CLI: 0 ok, 1 gate failed, 2 usage/runtime error.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from core.models import RunResult, RunSummary, TestCase

EXIT_OK, EXIT_GATE_FAILED, EXIT_ERROR = 0, 1, 2
BASELINE_VERSION = 1


class GateError(Exception):
    """Misconfiguration or unusable input — maps to exit code 2."""


@dataclass
class Check:
    name:   str
    passed: bool
    detail: str


@dataclass
class GateReport:
    target:   str
    overall:  dict
    suites:   list[dict]
    cases:    list[dict]
    checks:   list[Check] = field(default_factory=list)
    baseline: dict | None = None

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)

    @property
    def exit_code(self) -> int:
        return EXIT_OK if self.passed else EXIT_GATE_FAILED

    def to_dict(self) -> dict:
        return {
            "target":    self.target,
            "passed":    self.passed,
            "exit_code": self.exit_code,
            "overall":   self.overall,
            "suites":    self.suites,
            "checks":    [c.__dict__ for c in self.checks],
            "baseline":  self.baseline,
            "cases":     self.cases,
        }


def _key(suite: str, case_id: str) -> str:
    return f"{suite}::{case_id}"


def build_report(
    target: str,
    runs:   list[tuple[RunSummary, list[RunResult], list[TestCase]]],
) -> GateReport:
    """Aggregate one or more suite runs. `runs` holds (summary, results, cases) per suite."""
    cases, suites = [], []
    for summary, results, test_cases in runs:
        tags = {tc.id: list(tc.tags) for tc in test_cases}
        suites.append({
            "suite":      summary.suite,
            "run_id":     summary.run_id,
            "total":      summary.total_cases,
            "passed":     summary.passed_cases,
            "pass_rate":  round(summary.pass_rate, 4),
            "mean_score": round(summary.mean_score, 4),
        })
        for r in results:
            cases.append({
                "suite":  r.suite,
                "id":     r.test_case_id,
                "score":  r.final_score,
                "passed": r.passed,
                "tags":   tags.get(r.test_case_id, []),
                "error":  r.error,
            })

    total  = len(cases)
    passed = sum(1 for c in cases if c["passed"])
    overall = {
        "total":      total,
        "passed":     passed,
        "failed":     total - passed,
        "errored":    sum(1 for c in cases if c["error"]),
        "pass_rate":  round(passed / total, 4) if total else 0.0,
        "mean_score": round(sum(c["score"] for c in cases) / total, 4) if total else 0.0,
    }
    return GateReport(target=target, overall=overall, suites=suites, cases=cases)


def apply_gate(
    report:             GateReport,
    fail_under:         float | None = None,
    baseline:           dict  | None = None,
    fail_on_regression: float | None = None,
    require_tags:       list[str] | None = None,
) -> GateReport:
    """Add checks to the report. Raises GateError for configurations that cannot be judged."""
    total = report.overall["total"]
    if total == 0:
        raise GateError("no test cases ran — nothing to gate")
    if report.overall["errored"] == total:
        first = next(c["error"] for c in report.cases if c["error"])
        raise GateError(f"every case failed to get an agent answer (first error: {first})")

    rate = report.overall["pass_rate"]

    if fail_under is not None:
        report.checks.append(Check(
            "fail_under", rate >= fail_under,
            f"pass rate {rate:.2%} {'>=' if rate >= fail_under else '<'} {fail_under:.2%}",
        ))

    if baseline is not None:
        base_rate = float(baseline["overall"]["pass_rate"])
        drop_pp   = round((base_rate - rate) * 100, 2)
        base_cases = baseline.get("cases", {})
        newly_failing = [
            k for k, v in base_cases.items()
            if v.get("passed") and any(
                _key(c["suite"], c["id"]) == k and not c["passed"] for c in report.cases
            )
        ]
        report.baseline = {
            "pass_rate":      base_rate,
            "mean_score":     baseline["overall"].get("mean_score"),
            "pass_rate_drop_points": drop_pp,
            "newly_failing":  newly_failing,
        }
        if fail_on_regression is not None:
            ok = drop_pp <= fail_on_regression
            report.checks.append(Check(
                "fail_on_regression", ok,
                f"pass rate {base_rate:.2%} → {rate:.2%} ({-drop_pp:+.2f} pts, limit -{fail_on_regression:g})",
            ))

    for tag in require_tags or []:
        tagged = [c for c in report.cases if tag in c["tags"]]
        if not tagged:
            raise GateError(f"--require-tag {tag!r} matched no case in this run")
        failing = [c["id"] for c in tagged if not c["passed"]]
        report.checks.append(Check(
            f"require_tag:{tag}", not failing,
            f"{len(tagged) - len(failing)}/{len(tagged)} passed" + (f"; failing: {failing}" if failing else ""),
        ))

    return report


# ── baseline files ────────────────────────────────────────────────────────────

def export_baseline(report: GateReport, path: str | Path) -> None:
    data = {
        "verdict_baseline": BASELINE_VERSION,
        "created":  datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "target":   report.target,
        "overall":  {k: report.overall[k] for k in ("total", "passed", "pass_rate", "mean_score")},
        "cases":    {_key(c["suite"], c["id"]): {"score": c["score"], "passed": c["passed"]}
                     for c in report.cases},
    }
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def load_baseline(path: str | Path) -> dict:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise GateError(f"baseline not found: {path}")
    except json.JSONDecodeError as e:
        raise GateError(f"baseline is not valid JSON: {path}: {e}")
    try:
        float(data["overall"]["pass_rate"])
    except (KeyError, TypeError, ValueError):
        raise GateError(f"baseline has no overall.pass_rate: {path}")
    return data


# ── rendering ─────────────────────────────────────────────────────────────────

def render_json(report: GateReport) -> str:
    return json.dumps(report.to_dict(), indent=2)


def render_markdown(report: GateReport) -> str:
    o = report.overall
    status = "✅ PASSED" if report.passed else "❌ FAILED"
    lines = [
        f"## Verdict — {report.target}: {status}",
        "",
        f"**Pass rate:** {o['pass_rate']:.1%} ({o['passed']}/{o['total']}) · "
        f"**Mean score:** {o['mean_score']:.3f}",
        "",
    ]
    if report.checks:
        lines += ["| Check | Result | Detail |", "|---|---|---|"]
        lines += [f"| {c.name} | {'✅' if c.passed else '❌'} | {c.detail} |" for c in report.checks]
        lines.append("")
    if report.baseline and report.baseline["newly_failing"]:
        lines.append("**Newly failing vs baseline:** " +
                     ", ".join(f"`{k}`" for k in report.baseline["newly_failing"]))
        lines.append("")
    lines += ["| Suite | Case | Score | Pass | Tags | Error |", "|---|---|---|---|---|---|"]
    for c in report.cases:
        err = (c["error"] or "").replace("|", "\\|")[:80]
        lines.append(
            f"| {c['suite']} | {c['id']} | {c['score']:.3f} | {'✅' if c['passed'] else '❌'} "
            f"| {', '.join(c['tags'])} | {err} |"
        )
    return "\n".join(lines) + "\n"
