"""--retry-failed, --concurrency and --case-timeout, through the CLI (no network, no LLM)."""

import asyncio
import json

import pytest
from click.testing import CliRunner

import cli as cli_module
from adapters.base import AgentAdapter, register

ANSWER = {"answer": "ok", "traces": [{"agent": "sql_agent"}]}


@register
class _FlakyAdapter(AgentAdapter):
    """Fails the first call of each case, then answers."""

    name = "test-flaky"
    seen: set = set()

    async def run(self, input: dict) -> dict:
        key = input["question"]
        if key not in self.seen:
            self.seen.add(key)
            raise RuntimeError("transient")
        return ANSWER


@register
class _SlowAdapter(AgentAdapter):
    name = "test-slow"

    async def run(self, input: dict) -> dict:
        await asyncio.sleep(5)
        return ANSWER


@register
class _CountingAdapter(AgentAdapter):
    """Records the most calls in flight at once."""

    name = "test-counting"
    active = 0
    peak = 0

    async def run(self, input: dict) -> dict:
        cls = type(self)
        cls.active += 1
        cls.peak = max(cls.peak, cls.active)
        await asyncio.sleep(0.05)
        cls.active -= 1
        return ANSWER


@pytest.fixture
def suite(tmp_path):
    path = tmp_path / "exec.json"
    path.write_text(json.dumps({"suite": "exec", "cases": [
        {"id": f"c-{n}", "input": {"question": f"q{n}"},
         "expected": {"tool_calls": [{"name": "sql_agent", "required": True}]},
         "evaluators": ["tool_use"]}
        for n in range(6)
    ]}), encoding="utf-8")
    return path


def invoke(target, *args):
    return CliRunner().invoke(
        cli_module.cli,
        ["run", "--target", target, "--no-save", "-q", "--format", "json", *map(str, args)],
    )


def _report(result):
    return json.loads(result.stdout)


def test_retry_failed_counts_a_later_pass(suite):
    _FlakyAdapter.seen = set()
    r = invoke("test-flaky", "--suite", suite, "--fail-under", "1", "--retry-failed", "1")
    assert r.exit_code == 0, r.output
    assert _report(r)["overall"]["passed"] == 6


def test_without_retry_the_first_failure_stands(suite):
    _FlakyAdapter.seen = set()
    r = invoke("test-flaky", "--suite", suite, "--fail-under", "1")
    assert r.exit_code == 2  # every case errored: verdict cannot judge the run
    assert "every case failed" in r.output


def test_case_timeout_fails_the_case_with_an_error(suite):
    r = invoke("test-slow", "--suite", suite, "--id", "c-0", "--fail-under", "1",
               "--case-timeout", "0.1")
    assert r.exit_code == 2  # the only case errored: verdict cannot judge the run
    assert "timed out after 0.1s" in r.output


@pytest.mark.parametrize("limit", [1, 4])
def test_concurrency_bounds_calls_in_flight(suite, limit):
    _CountingAdapter.peak = 0
    r = invoke("test-counting", "--suite", suite, "--concurrency", limit)
    assert r.exit_code == 0, r.output
    assert _CountingAdapter.peak == limit


@pytest.mark.parametrize("args", [["--retry-failed", "9"], ["--concurrency", "0"],
                                  ["--case-timeout", "0"]])
def test_out_of_range_values_are_usage_errors(suite, args):
    assert invoke("mock", "--suite", suite, *args).exit_code == 2
