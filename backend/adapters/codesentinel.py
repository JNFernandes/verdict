"""
CodeSentinelAdapter — connects Verdict to the CodeSentinel review pipeline.

Two modes:
    direct    imports CodeSentinel's pipeline in-process
    http      calls CodeSentinel's FastAPI server over HTTP

Usage:
    adapter = CodeSentinelAdapter()
    adapter = CodeSentinelAdapter(mode="http", url="http://localhost:8001")
"""

import os
from adapters.base import AgentAdapter, register


@register
class CodeSentinelAdapter(AgentAdapter):
    """
    Adapter for the CodeSentinel code review pipeline.

    Converts Verdict test case input to CodeSentinel's expected format
    and normalises the output for evaluators.
    """

    name = "codesentinel"

    def __init__(
        self,
        mode: str = "http",
        url:  str = None,
    ):
        self.mode = mode
        self.url  = url or os.getenv("CODESENTINEL_URL", "http://localhost:8001")

    async def run(self, input: dict) -> dict:
        """
        Run code through the CodeSentinel review pipeline.

        Input format:
            {
                "code":     str,       the code to review
                "language": str,       e.g. "python"
                "filename": str,       e.g. "utils.py"
                "context":  str        optional context
            }

        Output format (normalised for evaluators):
            {
                "final_answer":     str,    the full review text
                "decision":         str,    "pass" | "block" | "request_changes"
                "severity_score":   int,    1-10
                "critical_issues":  list,
                "suggestions":      list,
                "traces":           list[dict],
                "selected_agents":  list[str],   derived from traces
            }
        """
        if self.mode == "direct":
            return await self._run_direct(input)
        return await self._run_http(input)

    async def _run_http(self, input: dict) -> dict:
        """Call the CodeSentinel FastAPI server."""
        import aiohttp

        payload = {
            "code":     input.get("code", ""),
            "language": input.get("language", "python"),
            "filename": input.get("filename", "code.py"),
            "context":  input.get("context", ""),
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.url}/review",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=120),
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise RuntimeError(f"CodeSentinel returned {resp.status}: {text[:200]}")
                data = await resp.json()
                return self._normalise(data)

    async def _run_direct(self, input: dict) -> dict:
        """Import and call CodeSentinel's pipeline directly."""
        try:
            import sys
            cs_path = os.getenv("CODESENTINEL_PATH", "../code_sentinel/backend")
            if cs_path not in sys.path:
                sys.path.insert(0, cs_path)

            from graph.pipeline import pipeline
            from graph.state import ReviewState

            initial_state: ReviewState = {
                "code":         input.get("code", ""),
                "language":     input.get("language", "python"),
                "filename":     input.get("filename", "code.py"),
                "context":      input.get("context", ""),
                "past_review":  None,
                "security_review":     None,
                "performance_review":  None,
                "quality_review":      None,
                "test_review":         None,
                "architecture_review": None,
                "final_review":        None,
                "severity_score":      None,
                "review_history":      [],
                "decision":            None,
                "gatekeeper_feedback": None,
                "revision_count":      0,
                "traces":              [],
            }

            result = await pipeline.ainvoke(initial_state)
            return self._normalise(dict(result))

        except ImportError as e:
            raise RuntimeError(
                f"Could not import CodeSentinel pipeline: {e}. "
                f"Set CODESENTINEL_PATH or use mode='http'."
            )

    def _normalise(self, raw: dict) -> dict:
        """Normalise CodeSentinel output for evaluators."""
        traces = raw.get("traces", [])

        # derive selected_agents from traces so ToolEvaluator works
        agent_traces = [
            t["agent"] for t in traces
            if isinstance(t, dict) and "agent" in t
            and t["agent"] not in ("memory_load", "memory_save")
        ]

        return {
            "final_answer":    raw.get("final_review", ""),
            "decision":        raw.get("decision", ""),
            "severity_score":  raw.get("severity_score", 0),
            "critical_issues": raw.get("critical_issues", []),
            "suggestions":     raw.get("suggestions", []),
            "nitpicks":        raw.get("nitpicks", []),
            "summary":         raw.get("summary", ""),
            "traces":          traces,
            "selected_agents": agent_traces,
            "memory_hit":      raw.get("memory_hit", False),
            "revision_count":  raw.get("revision_count", 0),
        }


# ── Mock adapter for testing without running real pipelines ───────────────────

@register
class MockAdapter(AgentAdapter):
    """
    Mock adapter — returns deterministic output for testing Verdict itself.
    No real agent system required.

    Usage:
        verdict run --suite example.json --target mock
    """

    name = "mock"

    def __init__(self, pass_rate: float = 0.8):
        self.pass_rate = pass_rate
        self._call_count = 0

    async def run(self, input: dict) -> dict:
        import random
        self._call_count += 1
        question = input.get("question", "")

        # deterministic based on question content
        mentions_paris  = "capital" in question.lower() or "france" in question.lower()
        mentions_plan   = "plan" in question.lower()
        mentions_revenue = "revenue" in question.lower()

        answer_parts = ["Based on the data analysis:"]
        if mentions_paris:
            answer_parts.append("Paris is the capital of France.")
        if mentions_plan:
            answer_parts.append("The pro plan has 87 customers.")
        if mentions_revenue:
            answer_parts.append("Monthly revenue for 2024 shows growth.")
        if len(answer_parts) == 1:
            answer_parts.append(f"Answer to: {question}")

        return {
            "final_answer":    " ".join(answer_parts),
            "selected_agents": ["sql_agent", "analyst_agent"],
            "question_type":   "lookup",
            "sql_query":       "SELECT COUNT(*) FROM customers WHERE plan = 'pro'",
            "query_results":   [{"count": 87}],
            "row_count":       1,
            "key_findings":    ["87 customers on pro plan"],
            "anomalies":       [],
            "chart_type":      None,
            "traces":          [
                {"agent": "supervisor",    "status": "ok", "duration_ms": 100, "tokens": 150},
                {"agent": "sql_agent",     "status": "ok", "duration_ms": 80,  "tokens": 120},
                {"agent": "analyst_agent", "status": "ok", "duration_ms": 200, "tokens": 180},
            ],
            "cost_usd":     0.0014,
            "total_tokens": 450,
        }