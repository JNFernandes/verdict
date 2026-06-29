"""
AriaAdapter — connects Verdict to the Aria analytics pipeline.

Two modes:
    direct    imports Aria's pipeline module and calls it in-process
              fastest, no HTTP overhead, requires Aria to be installed
    http      calls Aria's FastAPI server over HTTP
              works when Aria runs as a separate process
              set ARIA_URL in .env or pass url= to constructor

Usage:
    # direct mode (default)
    adapter = AriaAdapter()

    # http mode
    adapter = AriaAdapter(mode="http", url="http://localhost:8000")
"""

import os
import time
from adapters.base import AgentAdapter, register


@register
class AriaAdapter(AgentAdapter):
    """
    Adapter for the Aria analytics pipeline.

    Converts Verdict test case input to Aria's expected format
    and normalises the output for evaluators.
    """

    name = "aria"

    def __init__(
        self,
        mode:    str = "http",
        url:     str = None,
        db_path: str = "data/demo.db",
        db_type: str = "sqlite",
        user_id: str = "verdict",
    ):
        self.mode    = mode
        self.url     = url or os.getenv("ARIA_URL", "http://localhost:8000")
        self.db_path = db_path
        self.db_type = db_type
        self.user_id = user_id

    async def run(self, input: dict) -> dict:
        """
        Run a question through the Aria pipeline.

        Input format:
            {"question": "...", "db_path": "...", "db_type": "..."}

        Output format (normalised for evaluators):
            {
                "final_answer":    str,
                "selected_agents": list[str],
                "question_type":   str,
                "sql_query":       str | None,
                "query_results":   list | None,
                "row_count":       int | None,
                "key_findings":    list | None,
                "anomalies":       list | None,
                "chart_type":      str | None,
                "traces":          list[dict],
                "cost_usd":        float,
                "total_tokens":    int,
            }
        """
        if self.mode == "direct":
            return await self._run_direct(input)
        return await self._run_http(input)

    async def _run_http(self, input: dict) -> dict:
        """Call the Aria FastAPI server."""
        import aiohttp

        payload = {
            "question": input.get("question", ""),
            "db_path":  input.get("db_path",  self.db_path),
            "db_type":  input.get("db_type",  self.db_type),
            "user_id":  self.user_id,
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self.url}/ask",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=120),
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise RuntimeError(f"Aria returned {resp.status}: {text[:200]}")
                return await resp.json()

    async def _run_direct(self, input: dict) -> dict:
        """Import and call Aria's pipeline directly."""
        try:
            import sys
            aria_path = os.getenv("ARIA_PATH", "../aria/backend")
            if aria_path not in sys.path:
                sys.path.insert(0, aria_path)

            from graph.pipeline import pipeline
            from graph.state import AnalysisState

            initial_state: AnalysisState = {
                "question":            input.get("question", ""),
                "db_path":             input.get("db_path",  self.db_path),
                "db_type":             input.get("db_type",  self.db_type),
                "user_id":             self.user_id,
                "schema_memory":       None,
                "query_memory":        [],
                "user_preferences":    None,
                "selected_agents":     [],
                "question_type":       None,
                "complexity":          None,
                "schema_info":         None,
                "sql_query":           None,
                "query_results":       None,
                "row_count":           None,
                "analysis":            None,
                "key_findings":        None,
                "anomalies":           None,
                "data_quality_issues": None,
                "chart_config":        None,
                "chart_type":          None,
                "final_answer":        None,
                "answer_type":         None,
                "human_approved":      None,
                "human_feedback":      None,
                "iteration_count":     0,
                "total_tokens":        0,
                "cost_usd":            0.0,
                "traces":              [],
            }

            result = await pipeline.ainvoke(initial_state)
            return dict(result)

        except ImportError as e:
            raise RuntimeError(
                f"Could not import Aria pipeline: {e}. "
                f"Set ARIA_PATH or use mode='http'."
            )