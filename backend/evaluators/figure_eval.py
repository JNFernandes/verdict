"""
FigureEvaluator — are the NUMBERS in the answer correct?

The LLM judge can tell whether an answer sounds right; it can't tell whether €8,501,708.54 is the
true revenue. For data agents that's the question that matters most, so this evaluator checks it
with the data itself:

    1. run the test case's truth_sql on the database   → the true figures
    2. find the numbers in the agent's answer           (14,845,434.62 · €14.8M · 37.1% ...)
    3. a true figure is FOUND if an answer number matches it at the precision it was written:
       "€8.5M" matches 8,501,708.54 (± 50,000); "8,501,708.54" must match to the cent
    4. score = found / true figures

Zero tokens, deterministic, and impossible to fool with a confident-sounding wrong number.

The truth query should SELECT only the figures to check plus text labels: every NUMERIC cell of
its result is a figure the answer must contain (so don't select years or ids).

Test case:
    "expected": {"truth_sql": "SELECT channel, round(sum(net_amount_eur), 2) FROM ... GROUP BY 1"}
    "evaluators": ["figure", ...]

Database: expected.truth_db, else the FIGURE_DB environment variable (a DuckDB file, opened read-only).
"""

import os
import re
import time

from core.models import EvalResult, TestCase
from evaluators.base import Evaluator
from evaluators.text_eval import _extract_answer

NUMBER = re.compile(r"(?<![\w.\-/])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s?(%|M\b|k\b|K\b)?")
SCALE = {"M": 1_000_000, "k": 1_000, "K": 1_000}
SKIP = [re.compile(r"\b\d{4}-\d{2}(-\d{2})?\b"),          # dates and months
        re.compile(r"\b[A-Z]{2,}[-_]?\d+\b")]              # order numbers, SKUs


def numbers_in(text: str) -> list[tuple[float, float]]:
    """(value, tolerance) for every number in the text; the tolerance is half its last written digit."""
    for pattern in SKIP:
        text = pattern.sub(" ", text)
    out = []
    for m in NUMBER.finditer(text):
        whole, decimals, unit = m.group(1), m.group(2) or "", (m.group(3) or "").strip()
        scale = SCALE.get(unit, 1)
        value = float(whole.replace(",", "") + decimals) * scale
        tolerance = 0.5 * 10 ** -(len(decimals) - 1 if decimals else 0) * scale
        out.append((value, tolerance))
    return out


def truth_figures(sql: str, db: str) -> list[float]:
    import duckdb
    con = duckdb.connect(db, read_only=True)
    try:
        rows = con.execute(sql).fetchall()
    finally:
        con.close()
    figures = []
    for row in rows:
        for cell in row:
            if isinstance(cell, bool) or cell is None:
                continue
            try:
                figures.append(float(cell))
            except (TypeError, ValueError):
                continue                                  # text labels: channel names, products...
    return figures


def found(figure: float, answer_numbers: list[tuple[float, float]]) -> bool:
    return any(abs(figure - value) <= tolerance + abs(figure) * 1e-9 for value, tolerance in answer_numbers)


class FigureEvaluator(Evaluator):
    name = "figure"

    async def evaluate(self, test_case: TestCase, agent_output: dict) -> EvalResult:
        start = time.time()
        sql = test_case.expected.truth_sql
        db = test_case.expected.truth_db or os.getenv("FIGURE_DB", "")
        if not sql or not db:
            return EvalResult(self.name, 0.0, False, {"tokens": 0},
                              "No truth_sql or database (truth_db / FIGURE_DB) for this case")

        truths = truth_figures(sql, db)
        answer = _extract_answer(agent_output)
        numbers = numbers_in(answer)
        hits = [t for t in truths if found(t, numbers)]
        misses = [t for t in truths if not found(t, numbers)]
        score = round(len(hits) / len(truths), 4) if truths else 0.0

        reasoning = (f"{len(hits)}/{len(truths)} true figures found in the answer"
                     + (f"; missing {', '.join(f'{m:,.2f}' for m in misses[:5])}" if misses else ""))
        return EvalResult(
            evaluator   = self.name,
            score       = score,
            passed      = self.passes(score),
            metrics     = {"true_figures": truths, "found": hits, "missing": misses,
                           "answer_numbers": [v for v, _ in numbers][:50], "tokens": 0},
            reasoning   = reasoning,
            duration_ms = int((time.time() - start) * 1000),
        )
