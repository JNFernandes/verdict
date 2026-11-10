"""
LusitaniaAdapter — connects Verdict to the Lusitânia data assistant (Project 5).

Direct mode only: imports the assistant's LangGraph graph and calls it in-process, like main.py.

    LUSITANIA_PATH   the assistant's backend folder (default: C:/Projects/LusitaniaAssistant/backend)
    FIGURE_DB        set automatically to the assistant's agent_gold.duckdb, so FigureEvaluator
                     computes the true figures on exactly the data the agent queried

Two targets, the same agent with a different model, to compare them on the same suite:

    verdict run --suite test_suites/lusitania.json --target lusitania          (Haiku)
    verdict run --suite test_suites/lusitania.json --target lusitania-sonnet   (Sonnet)

The assistant reads its API key from its own backend/.env. ASSISTANT_MOCK=true runs the suite
without API calls (mock Claude): useful to check the wiring, the scores mean nothing.
"""

import asyncio
import os
import sys
import threading
from pathlib import Path

from adapters.base import AgentAdapter, register

DEFAULT_PATH = "C:/Projects/LusitaniaAssistant/backend"


@register
class LusitaniaAdapter(AgentAdapter):
    name = "lusitania"
    model = "claude-haiku-5-5"

    def __init__(self, path: str = None):
        self.path = Path(path or os.getenv("LUSITANIA_PATH", DEFAULT_PATH))
        self._graph = None
        self._lock = threading.Lock()         # the runner runs 3 cases at once: build the graph once

    def _load(self):
        with self._lock:
            if self._graph is not None:
                return
            if not self.path.exists():
                raise RuntimeError(f"Lusitânia assistant not found at {self.path}: set LUSITANIA_PATH")
            if str(self.path) not in sys.path:
                sys.path.insert(0, str(self.path))
            import config
            from graph.pipeline import ask, build_graph
            from tools.client import get_client
            from tools.registry import Resources

            os.environ.setdefault("FIGURE_DB", str(config.AGENT_GOLD_DB))
            resources = Resources()
            if config.DOCS_INDEX_DB.exists():
                resources.embedder                      # load the embedding model now, not in 3 threads
            self._ask = ask
            self._graph = build_graph(get_client(), resources, model=self.model)

    async def run(self, input: dict) -> dict:
        """
        Input:  {"question": "..."}
        Output (normalised for the evaluators):
            final_answer   the answer the user would see (after the answer check)
            tool_calls     the tools the agent called, in order   → ToolEvaluator
            sql_query      the SQL it ran (query_gold, make_chart) → shown to the LLM judge
            ungrounded     numbers the agent's own answer check could not trace
            steps, total_tokens, cost_usd, trace (not "traces": ToolEvaluator would read that key)
        """
        await asyncio.to_thread(self._load)
        state = await asyncio.to_thread(self._ask, self._graph, input.get("question", ""))
        traces = state.get("traces", [])
        tools = [t["step"] for t in traces if t["step"] not in ("agent", "answer_check")]
        sqls = [t["metadata"]["sql"] for t in traces if t["metadata"].get("sql")]
        return {
            "model":        self.model,                 # which Claude answered (stored with the results)
            "final_answer": state.get("answer", ""),
            "tool_calls":   tools,
            "sql_query":    " ;\n".join(sqls) or None,
            "ungrounded":   state.get("ungrounded", []),
            "steps":        state.get("steps", 0),
            "total_tokens": state.get("input_tokens", 0) + state.get("output_tokens", 0),
            "cost_usd":     round(state.get("cost_usd", 0.0), 6),
            "trace":        traces,
        }


@register
class LusitaniaSonnetAdapter(LusitaniaAdapter):
    name = "lusitania-sonnet"
    model = "claude-sonnet-5-5"
