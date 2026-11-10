"""
Core data models for Verdict.

These are plain Python dataclasses — no database dependencies.
The store layer handles persistence separately.

Three levels of data:

    TestCase      a single test — input, expected output, which evaluators to run
    EvalResult    the result of one evaluator on one test case
    RunResult     all results from running one test case through all evaluators
    RunSummary    aggregate stats for a full test suite run
"""

from dataclasses import dataclass, field
from typing import Optional
from datetime import datetime


# ── Test case ─────────────────────────────────────────────────────────────────

@dataclass
class ExpectedOutput:
    """
    What we expect the agent to produce.
    All fields are optional — include only what you want to check.
    """
    # text quality checks (used by TextEvaluator)
    answer_mentions:  list[str] = field(default_factory=list)  # keywords expected in answer
    answer_excludes:  list[str] = field(default_factory=list)  # keywords that should NOT appear
    min_length:       int = 0                                   # minimum answer length in chars

    # SQL checks (used by TextEvaluator for Aria)
    sql_contains:     list[str] = field(default_factory=list)  # SQL keywords expected
    min_rows:         int = 0                                   # minimum rows returned

    # tool use checks (used by ToolEvaluator)
    tool_calls:       list[dict] = field(default_factory=list) # [{"name": "sql_agent", "required": true}]
    forbidden_tools:  list[str]  = field(default_factory=list) # tools that must NOT be called

    # scoring criteria for LLM-as-judge
    criteria:         str = ""   # human-readable description of what "good" looks like

    # figure checks (used by FigureEvaluator): the query whose numeric cells are the true figures
    truth_sql:        str = ""   # e.g. "SELECT channel, round(sum(net_amount_eur), 2) FROM ... GROUP BY 1"
    truth_db:         str = ""   # DuckDB file to run it on (else the FIGURE_DB environment variable)


@dataclass
class TestCase:
    """
    A single test case. Loaded from JSON, run by the Runner.

    Fields:
        id          unique identifier — used in reports and regression tracking
        suite       which test suite this belongs to (e.g. "aria_sql")
        description human-readable description of what this test checks
        input       dict passed directly to the agent adapter
        expected    what we expect the agent to produce
        evaluators  which evaluators to run (text, tool_use, composite)
        weight      importance of this test case in suite scoring (default 1.0)
        tags        optional labels for filtering (e.g. ["regression", "smoke"])
    """
    id:          str
    suite:       str
    description: str
    input:       dict
    expected:    ExpectedOutput
    evaluators:  list[str]         = field(default_factory=lambda: ["text"])
    weight:      float             = 1.0
    tags:        list[str]         = field(default_factory=list)


# ── Evaluation results ────────────────────────────────────────────────────────

@dataclass
class EvalResult:
    """
    Result from a single evaluator on a single test case.
    Score is always normalised to 0.0–1.0.
    """
    evaluator:  str            # "text" | "tool_use" | "composite"
    score:      float          # 0.0–1.0
    passed:     bool           # score >= threshold (default 0.7)
    metrics:    dict           # evaluator-specific breakdown
    reasoning:  str            # why this score was given
    duration_ms: int = 0       # how long the evaluator took


@dataclass
class RunResult:
    """
    All evaluation results for a single test case in a single run.
    """
    test_case_id:  str
    suite:         str
    run_id:        str
    agent_output:  dict              # raw output from the agent adapter
    eval_results:  list[EvalResult]  # one per evaluator
    final_score:   float             # weighted composite of all evaluators
    passed:        bool
    error:         Optional[str] = None   # if the agent or evaluator crashed
    duration_ms:   int = 0


# ── Run summary ───────────────────────────────────────────────────────────────

@dataclass
class RunSummary:
    """
    Aggregate stats for a complete test suite run.
    Stored in SQLite after each verdict run command.
    """
    run_id:        str
    suite:         str
    target:        str           # which agent was evaluated (e.g. "aria", "codesentinel")
    timestamp:     str           # ISO format
    total_cases:   int
    passed_cases:  int
    failed_cases:  int
    mean_score:    float
    pass_rate:     float         # passed_cases / total_cases
    min_score:     float
    max_score:     float
    total_tokens:  int           # tokens used by evaluators
    duration_ms:   int           # total wall time
    notes:         str = ""      # optional human annotation

    @property
    def failed_rate(self) -> float:
        return 1.0 - self.pass_rate

    @classmethod
    def from_results(
        cls,
        run_id: str,
        suite: str,
        target: str,
        results: list[RunResult],
        duration_ms: int = 0,
    ) -> "RunSummary":
        """Build a RunSummary from a list of RunResults."""
        scores    = [r.final_score for r in results]
        passed    = sum(1 for r in results if r.passed)
        tokens    = sum(
            m.get("tokens", 0)
            for r in results
            for e in r.eval_results
            for m in [e.metrics]
        )

        return cls(
            run_id       = run_id,
            suite        = suite,
            target       = target,
            timestamp    = datetime.now().isoformat(),
            total_cases  = len(results),
            passed_cases = passed,
            failed_cases = len(results) - passed,
            mean_score   = sum(scores) / len(scores) if scores else 0.0,
            pass_rate    = passed / len(results) if results else 0.0,
            min_score    = min(scores) if scores else 0.0,
            max_score    = max(scores) if scores else 0.0,
            total_tokens = tokens,
            duration_ms  = duration_ms,
        )


# ── Regression ────────────────────────────────────────────────────────────────

@dataclass
class RegressionReport:
    """
    Comparison between two runs of the same suite.
    Produced by `verdict compare --run-a X --run-b Y`.
    """
    run_a:         str
    run_b:         str
    suite:         str
    score_delta:   float          # run_b.mean_score - run_a.mean_score
    is_regression: bool           # score_delta < -REGRESSION_THRESHOLD
    regressions:   list[dict]     # test cases that got worse
    improvements:  list[dict]     # test cases that got better
    stable:        list[dict]     # test cases that stayed the same

    REGRESSION_THRESHOLD = 0.05   # 5% drop triggers a regression alert