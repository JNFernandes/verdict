import time
from evaluators.base import Evaluator, PASS_THRESHOLD
from core.models import TestCase, EvalResult


def _extract_tools_called(agent_output: dict) -> list[str]:
    # an empty selected_agents falls through to traces (e.g. ecommerce-ai reports tools only there)
    if agent_output.get("selected_agents"):
        return list(agent_output["selected_agents"])
    if "traces" in agent_output:
        return [
            t["agent"] for t in agent_output["traces"]
            if isinstance(t, dict) and "agent" in t
        ]
    if "tool_calls" in agent_output:
        calls = agent_output["tool_calls"]
        if isinstance(calls, list):
            return [
                c.get("name", c) if isinstance(c, dict) else str(c)
                for c in calls
            ]
    return []


class ToolEvaluator(Evaluator):
    name = "tool_use"

    async def evaluate(self, test_case: TestCase, agent_output: dict) -> EvalResult:
        start = time.time()

        expected_calls   = test_case.expected.tool_calls
        forbidden        = test_case.expected.forbidden_tools
        actual_tools     = _extract_tools_called(agent_output)
        actual_set       = set(actual_tools)

        required         = [c["name"] for c in expected_calls if c.get("required", True)]
        optional         = [c["name"] for c in expected_calls if not c.get("required", True)]
        missing          = [t for t in required if t not in actual_set]
        forbidden_called = [t for t in forbidden if t in actual_set]
        unexpected       = [
            t for t in actual_tools
            if t not in required and t not in optional and t not in forbidden
        ]

        if forbidden_called:
            score     = 0.0
            reasoning = f"Forbidden tools called: {forbidden_called}"
        elif missing:
            deduction = len(missing) / max(len(required), 1)
            score     = max(0.0, 1.0 - deduction)
            reasoning = f"Missing required tools: {missing}"
        else:
            score     = 1.0
            reasoning = f"All required tools called correctly: {required}"

        score = round(score, 4)

        return EvalResult(
            evaluator   = self.name,
            score       = score,
            passed      = self.passes(score),
            metrics     = {
                "required_tools":   required,
                "optional_tools":   optional,
                "forbidden_tools":  forbidden,
                "actual_tools":     actual_tools,
                "missing_tools":    missing,
                "forbidden_called": forbidden_called,
                "unexpected_tools": unexpected,
                "tokens":           0,
            },
            reasoning   = reasoning,
            duration_ms = int((time.time() - start) * 1000),
        )