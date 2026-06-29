"""
CompositeEvaluator — combines multiple evaluators with weights.

Instead of running one evaluator, runs several and combines their
scores into a single weighted final score.

Example:
    CompositeEvaluator([
        (TextEvaluator(),  0.7),   # semantic quality worth 70%
        (ToolEvaluator(),  0.3),   # structural correctness worth 30%
    ])

This is better than the notebook's simple average because:
    - weights are explicit and documented
    - each dimension is separately visible in the output
    - you can tune weights per test suite
"""

import asyncio
import time
from evaluators.base import Evaluator, PASS_THRESHOLD
from core.models import TestCase, EvalResult


class CompositeEvaluator(Evaluator):
    """
    Combines multiple evaluators with configurable weights.

    Weights are normalised automatically so they don't need to sum to 1.0.
    Each component evaluator runs independently (in parallel if possible).
    """

    name = "composite"

    def __init__(self, components: list[tuple[Evaluator, float]]):
        """
        Args:
            components: list of (evaluator, weight) tuples
                        e.g. [(TextEvaluator(), 0.7), (ToolEvaluator(), 0.3)]
        """
        if not components:
            raise ValueError("CompositeEvaluator requires at least one component")

        self.components = components

        # normalise weights so they sum to 1.0
        total = sum(w for _, w in components)
        self.weights = [w / total for _, w in components]
        self.evaluators = [e for e, _ in components]

    async def evaluate(
        self,
        test_case:    TestCase,
        agent_output: dict,
    ) -> EvalResult:
        start = time.time()

        # run all component evaluators in parallel
        results = await asyncio.gather(
            *[e.evaluate(test_case, agent_output) for e in self.evaluators],
            return_exceptions=True,
        )

        components_out = []
        final_score    = 0.0

        for i, (result, weight) in enumerate(zip(results, self.weights)):
            evaluator_name = self.evaluators[i].name

            if isinstance(result, Exception):
                # component failed — treat as 0.0 for this component
                components_out.append({
                    "evaluator": evaluator_name,
                    "weight":    round(weight, 3),
                    "score":     0.0,
                    "weighted":  0.0,
                    "passed":    False,
                    "error":     str(result),
                })
            else:
                weighted = result.score * weight
                final_score += weighted
                components_out.append({
                    "evaluator": evaluator_name,
                    "weight":    round(weight, 3),
                    "score":     result.score,
                    "weighted":  round(weighted, 4),
                    "passed":    result.passed,
                    "metrics":   result.metrics,
                    "reasoning": result.reasoning,
                })

        final_score = round(min(1.0, max(0.0, final_score)), 4)

        # total tokens across all component evaluators
        total_tokens = sum(
            c.get("metrics", {}).get("tokens", 0)
            for c in components_out
            if isinstance(c.get("metrics"), dict)
        )

        # build a combined reasoning string
        reasonings = [
            f"{c['evaluator']} ({c['score']:.2f}): {c.get('reasoning', '')}"
            for c in components_out
        ]
        reasoning = " | ".join(reasonings)

        metrics = {
            "components":   components_out,
            "tokens":       total_tokens,
        }

        return EvalResult(
            evaluator   = self.name,
            score       = final_score,
            passed      = self.passes(final_score),
            metrics     = metrics,
            reasoning   = reasoning,
            duration_ms = int((time.time() - start) * 1000),
        )


# ── Preset configurations ─────────────────────────────────────────────────────

def default_composite() -> CompositeEvaluator:
    """
    Standard composite: 70% text quality, 30% tool use.
    Good default for most agent evaluation tasks.
    """
    from evaluators.text_eval import TextEvaluator
    from evaluators.tool_eval import ToolEvaluator
    return CompositeEvaluator([
        (TextEvaluator(),  0.7),
        (ToolEvaluator(),  0.3),
    ])


def text_only() -> CompositeEvaluator:
    """For test cases where tool use is not relevant."""
    from evaluators.text_eval import TextEvaluator
    return CompositeEvaluator([(TextEvaluator(), 1.0)])


def tool_heavy() -> CompositeEvaluator:
    """For test cases where routing correctness matters more than text quality."""
    from evaluators.text_eval import TextEvaluator
    from evaluators.tool_eval import ToolEvaluator
    return CompositeEvaluator([
        (TextEvaluator(),  0.3),
        (ToolEvaluator(),  0.7),
    ])