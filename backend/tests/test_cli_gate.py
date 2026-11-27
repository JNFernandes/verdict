"""CI gate flags, exercised through the CLI with MockAdapter (no network, no LLM)."""

import json

import pytest
from click.testing import CliRunner

import cli as cli_module
from adapters.base import AgentAdapter, register


@register
class _FailingAdapter(AgentAdapter):
    name = "test-failing"

    async def run(self, input: dict) -> dict:
        raise RuntimeError("service down")


def _case(cid, tools, tags=()):
    # MockAdapter always reports sql_agent + analyst_agent
    return {
        "id": cid, "input": {"question": "q"},
        "expected": {"tool_calls": [{"name": t, "required": True} for t in tools]},
        "evaluators": ["tool_use"], "tags": list(tags),
    }


@pytest.fixture
def suite(tmp_path):
    """4 cases: 3 pass, 1 fails (requires a tool the mock never calls) → pass rate 0.75."""
    path = tmp_path / "gate.json"
    path.write_text(json.dumps({"suite": "gate", "cases": [
        _case("ok-1", ["sql_agent"]),
        _case("ok-2", ["analyst_agent"], tags=["safety_critical"]),
        _case("ok-3", ["sql_agent", "analyst_agent"]),
        _case("bad-1", ["refund_agent"], tags=["risky"]),
    ]}), encoding="utf-8")
    return path


def invoke(*args):
    return CliRunner().invoke(cli_module.cli, ["run", "--target", "mock", "--no-save", "-q", *map(str, args)])


# ── legacy behaviour ──────────────────────────────────────────────────────────

def test_no_gate_flags_exit_0_even_with_failures(suite):
    r = invoke("--suite", suite)
    assert r.exit_code == 0, r.output
    assert "Gate" not in r.output


def test_no_gate_flags_missing_suite_keeps_exit_1(tmp_path):
    assert invoke("--suite", tmp_path / "missing.json").exit_code == 1


# ── --fail-under ──────────────────────────────────────────────────────────────

def test_fail_under_pass(suite):
    assert invoke("--suite", suite, "--fail-under", 0.75).exit_code == 0


def test_fail_under_fail(suite):
    r = invoke("--suite", suite, "--fail-under", 0.8)
    assert r.exit_code == 1
    assert "Gate failed" in r.output


def test_fail_under_out_of_range_is_usage_error(suite):
    assert invoke("--suite", suite, "--fail-under", 1.5).exit_code == 2


def test_gate_missing_suite_is_exit_2(tmp_path):
    assert invoke("--suite", tmp_path / "missing.json", "--fail-under", 0.5).exit_code == 2


def test_gate_all_cases_errored_is_exit_2(suite):
    r = CliRunner().invoke(cli_module.cli, ["run", "--target", "test-failing", "--no-save", "-q",
                                            "--suite", str(suite), "--fail-under", 0])
    assert r.exit_code == 2
    assert "service down" in r.output


# ── --require-tag ─────────────────────────────────────────────────────────────

def test_require_tag_passing_cases(suite):
    assert invoke("--suite", suite, "--require-tag", "safety_critical").exit_code == 0


def test_require_tag_fails_regardless_of_average(suite):
    r = invoke("--suite", suite, "--require-tag", "risky", "--fail-under", 0.5)
    assert r.exit_code == 1
    assert "bad-1" in r.output


def test_require_tag_matching_nothing_is_exit_2(suite):
    assert invoke("--suite", suite, "--require-tag", "nope").exit_code == 2


# ── baseline / --fail-on-regression ───────────────────────────────────────────

def test_export_baseline(suite, tmp_path):
    out = tmp_path / "base" / "baseline.json"
    assert invoke("--suite", suite, "--export-baseline", out).exit_code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["overall"]["pass_rate"] == 0.75
    assert data["cases"]["gate::bad-1"]["passed"] is False


def _baseline(tmp_path, rate, cases=None):
    p = tmp_path / "baseline.json"
    p.write_text(json.dumps({"overall": {"pass_rate": rate}, "cases": cases or {}}), encoding="utf-8")
    return p


def test_regression_within_limit(suite, tmp_path):
    b = _baseline(tmp_path, 1.0)   # 100% → 75% = 25 points
    assert invoke("--suite", suite, "--baseline", b, "--fail-on-regression", 25).exit_code == 0


def test_regression_beyond_limit(suite, tmp_path):
    b = _baseline(tmp_path, 1.0, {"gate::bad-1": {"passed": True, "score": 1.0}})
    r = invoke("--suite", suite, "--baseline", b, "--fail-on-regression", 10, "--format", "json")
    assert r.exit_code == 1
    report = json.loads(r.stdout)
    assert report["baseline"]["pass_rate_drop_points"] == 25.0
    assert report["baseline"]["newly_failing"] == ["gate::bad-1"]


def test_roundtrip_exported_baseline_no_regression(suite, tmp_path):
    b = tmp_path / "b.json"
    invoke("--suite", suite, "--export-baseline", b)
    assert invoke("--suite", suite, "--baseline", b, "--fail-on-regression", 0).exit_code == 0


def test_fail_on_regression_without_baseline_is_usage_error(suite):
    assert invoke("--suite", suite, "--fail-on-regression", 5).exit_code == 2


def test_missing_or_invalid_baseline_is_exit_2(suite, tmp_path):
    assert invoke("--suite", suite, "--baseline", tmp_path / "nope.json").exit_code == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert invoke("--suite", suite, "--baseline", bad).exit_code == 2


# ── --format ──────────────────────────────────────────────────────────────────

def test_format_json_stdout_is_pure_json(suite):
    r = invoke("--suite", suite, "--format", "json", "--fail-under", 0.5)
    assert r.exit_code == 0
    report = json.loads(r.stdout)
    assert report["passed"] is True
    assert report["overall"] == {"total": 4, "passed": 3, "failed": 1, "errored": 0,
                                 "pass_rate": 0.75, "mean_score": 0.75}
    assert {c["id"] for c in report["cases"]} == {"ok-1", "ok-2", "ok-3", "bad-1"}


def test_format_markdown(suite):
    r = invoke("--suite", suite, "--format", "markdown", "--fail-under", 0.9)
    assert r.exit_code == 1
    assert r.stdout.startswith("## Verdict — mock: ❌ FAILED")
    assert "| fail_under | ❌ |" in r.stdout


# ── --suite directory ─────────────────────────────────────────────────────────

def test_suite_directory_aggregates(suite, tmp_path):
    (tmp_path / "second.json").write_text(json.dumps({"suite": "second", "cases": [
        _case("s-1", ["sql_agent"]),
    ]}), encoding="utf-8")
    r = invoke("--suite", tmp_path, "--format", "json")
    assert r.exit_code == 0
    report = json.loads(r.stdout)
    assert report["overall"]["total"] == 5
    assert sorted(s["suite"] for s in report["suites"]) == ["gate", "second"]
