"""
Base evaluator class.

Every evaluator in Verdict implements this interface.
One method: evaluate() → EvalResult

This is what makes the framework extensible — a new evaluator
is just a class that inherits from Evaluator and implements evaluate().
"""

from abc import ABC, abstractmethod
from core.models import TestCase, EvalResult

PASS_THRESHOLD = 0.7   # score >= this is considered a pass


class Evaluator(ABC):
    """
    Abstract base class for all evaluators.

    Subclasses:
        TextEvaluator      LLM-as-judge scoring
        ToolEvaluator      exact match tool use checking
        CompositeEvaluator combines multiple evaluators with weights
    """

    name: str = "base"

    @abstractmethod
    async def evaluate(
        self,
        test_case:    TestCase,
        agent_output: dict,
    ) -> EvalResult:
        """
        Evaluate agent output against a test case.

        Args:
            test_case:    the test case with expected output
            agent_output: raw dict returned by the agent adapter

        Returns:
            EvalResult with score 0.0–1.0, metrics breakdown, and reasoning
        """
        ...

    def passes(self, score: float) -> bool:
        """Returns True if score meets the pass threshold."""
        return score >= PASS_THRESHOLD