"""
Runner — orchestrates a full test suite evaluation run.

Flow:
    1. load test cases from JSON
    2. for each test case:
       a. call adapter.run(input) to get agent output
       b. run selected evaluators on the output
       c. build RunResult
    3. build RunSummary with aggregate stats
    4. save everything to SQLite
    5. return results for CLI display

The Runner knows nothing about specific agents or evaluators.
It delegates to adapters (what to call) and evaluators (how to score).
"""

import asyncio
import time
import uuid
from datetime import datetime

from core.models import (
    TestCase, EvalResult, RunResult, RunSummary, RegressionReport
)
from core.loader import load_suite, filter_cases
from store.database import (
    init_db, save_run, save_results, generate_run_id, compare_runs, list_runs
)
from evaluators.base import Evaluator
from evaluators.text_eval import TextEvaluator
from evaluators.tool_eval import ToolEvaluator
from evaluators.composite import CompositeEvaluator
from evaluators.figure_eval import FigureEvaluator
from evaluators.keyword_eval import KeywordEvaluator
from adapters.base import AgentAdapter

# how many test cases to run in parallel
MAX_CONCURRENT = 3


# ── Evaluator registry ────────────────────────────────────────────────────────

def _get_evaluators(names: list[str]) -> list[Evaluator]:
    """
    Build evaluator instances from a list of names.
    Names come from the test case's "evaluators" field.
    """
    result = []
    for name in names:
        if name == "text":
            result.append(TextEvaluator())
        elif name == "tool_use":
            result.append(ToolEvaluator())
        elif name == "figure":
            result.append(FigureEvaluator())
        elif name == "keywords":
            result.append(KeywordEvaluator())
        elif name == "composite":
            result.append(CompositeEvaluator([
                (TextEvaluator(),  0.7),
                (ToolEvaluator(),  0.3),
            ]))
        else:
            print(f"  Warning: unknown evaluator '{name}' — skipping")
    return result


# ── Single test case execution ────────────────────────────────────────────────

async def run_test_case(
    test_case: TestCase,
    adapter:   AgentAdapter,
    run_id:    str,
    verbose:   bool = True,
    timeout:   float | None = None,
) -> RunResult:
    """
    Run one test case:
        1. call adapter to get agent output
        2. run each evaluator
        3. return RunResult

    `timeout` (seconds) bounds the agent call; a timeout fails the case with an error.
    """
    start = time.time()

    if verbose:
        print(f"  [{test_case.id}] {test_case.description[:60]}")

    # step 1 — call the agent
    try:
        agent_output = await asyncio.wait_for(adapter.run(test_case.input), timeout)
    except Exception as e:
        if isinstance(e, asyncio.TimeoutError):
            e = TimeoutError(f"case timed out after {timeout:g}s")
        duration = int((time.time() - start) * 1000)
        if verbose:
            print(f"    ✗ agent failed: {e}")
        return RunResult(
            test_case_id = test_case.id,
            suite        = test_case.suite,
            run_id       = run_id,
            agent_output = {},
            eval_results = [],
            final_score  = 0.0,
            passed       = False,
            error        = str(e),
            duration_ms  = duration,
        )

    # step 2 — run evaluators
    evaluators   = _get_evaluators(test_case.evaluators)
    eval_results = []

    for evaluator in evaluators:
        try:
            result = await evaluator.evaluate(test_case, agent_output)
            eval_results.append(result)
            if verbose:
                status = "✓" if result.passed else "✗"
                print(f"    {status} {evaluator.name}: {result.score:.2f}  {result.reasoning[:60]}")
        except Exception as e:
            eval_results.append(EvalResult(
                evaluator   = evaluator.name,
                score       = 0.0,
                passed      = False,
                metrics     = {"error": str(e)},
                reasoning   = f"Evaluator crashed: {e}",
                duration_ms = 0,
            ))
            if verbose:
                print(f"    ✗ {evaluator.name}: crashed — {e}")

    # step 3 — compute final score (weighted by test case weight, averaged across evaluators)
    if eval_results:
        final_score = sum(e.score for e in eval_results) / len(eval_results)
    else:
        final_score = 0.0

    final_score = round(final_score, 4)
    passed      = final_score >= 0.7   # PASS_THRESHOLD
    duration    = int((time.time() - start) * 1000)

    return RunResult(
        test_case_id = test_case.id,
        suite        = test_case.suite,
        run_id       = run_id,
        agent_output = agent_output,
        eval_results = eval_results,
        final_score  = final_score,
        passed       = passed,
        duration_ms  = duration,
    )


# ── Full suite run ────────────────────────────────────────────────────────────

async def run_suite(
    suite_path: str,
    adapter:    AgentAdapter,
    run_id:     str        = None,
    tags:       list[str]  = None,
    ids:        list[str]  = None,
    verbose:    bool       = True,
    save:       bool       = True,
    concurrency:  int          = MAX_CONCURRENT,
    retry_failed: int          = 0,
    case_timeout: float | None = None,
) -> tuple[RunSummary, list[RunResult]]:
    """
    Run a full test suite against an agent adapter.

    Args:
        suite_path: path to the JSON test suite file
        adapter:    the agent adapter to evaluate
        run_id:     custom run ID (generated if not provided)
        tags:       only run cases with these tags
        ids:        only run specific case IDs
        verbose:    print progress to terminal
        save:       save results to SQLite
        concurrency:  test cases run at once
        retry_failed: re-run a failed case up to N more times; a later pass counts as a pass
        case_timeout: seconds allowed for one agent call (None: the adapter's own limit)

    Returns:
        (RunSummary, list of RunResult)
    """
    start  = time.time()
    run_id = run_id or generate_run_id()

    # load and filter test cases
    suite_name, cases = load_suite(suite_path)
    cases = filter_cases(cases, tags=tags, ids=ids)

    if verbose:
        print(f"\nVerdict — {suite_name} → {adapter.name}")
        print(f"Run ID: {run_id}")
        print(f"Cases:  {len(cases)}")
        print("─" * 60)

    # initialise the database
    if save:
        init_db()

    # run test cases with limited concurrency
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def run_with_semaphore(tc):
        result = None
        for attempt in range(1 + max(0, retry_failed)):
            if attempt and verbose:
                print(f"  [{tc.id}] retry {attempt}/{retry_failed}")
            async with semaphore:
                result = await run_test_case(tc, adapter, run_id, verbose, case_timeout)
            if result.passed:
                break
        return result

    results = await asyncio.gather(
        *[run_with_semaphore(tc) for tc in cases],
        return_exceptions=True,
    )

    # handle any top-level exceptions
    clean_results = []
    for tc, result in zip(cases, results):
        if isinstance(result, Exception):
            clean_results.append(RunResult(
                test_case_id = tc.id,
                suite        = suite_name,
                run_id       = run_id,
                agent_output = {},
                eval_results = [],
                final_score  = 0.0,
                passed       = False,
                error        = str(result),
                duration_ms  = 0,
            ))
        else:
            clean_results.append(result)

    duration = int((time.time() - start) * 1000)

    # build summary
    summary = RunSummary.from_results(
        run_id      = run_id,
        suite       = suite_name,
        target      = adapter.name,
        results     = clean_results,
        duration_ms = duration,
    )

    # save to SQLite
    if save:
        save_run(summary)
        save_results(clean_results)

    if verbose:
        _print_summary(summary)

    return summary, clean_results


# ── Regression check ──────────────────────────────────────────────────────────

def check_regression(suite: str) -> tuple[bool, RegressionReport | None]:
    """
    Compare the last two runs of a suite.
    Returns (is_regression, report).
    Called automatically after each run.
    """
    runs = list_runs(suite=suite, limit=2)
    if len(runs) < 2:
        return False, None

    report = compare_runs(runs[1].run_id, runs[0].run_id)
    if not report:
        return False, None

    return report.is_regression, report


# ── Terminal output ───────────────────────────────────────────────────────────

def _print_summary(summary: RunSummary) -> None:
    print("─" * 60)
    passed = "✓" if summary.pass_rate >= 0.8 else "✗"
    print(f"{passed} {summary.suite}  →  {summary.target}")
    print(f"  Score:     {summary.mean_score:.2f}  ({summary.min_score:.2f}–{summary.max_score:.2f})")
    print(f"  Pass rate: {summary.pass_rate:.0%}  ({summary.passed_cases}/{summary.total_cases})")
    print(f"  Tokens:    {summary.total_tokens:,}")
    print(f"  Wall time: {summary.duration_ms:,}ms")
    print(f"  Run ID:    {summary.run_id}")