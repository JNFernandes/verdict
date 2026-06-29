"""
AgentAdapter — the interface every agent system must implement.

One method: run(input) → output dict

This is the entire adapter contract. Ten lines to connect
any agent system to Verdict.

Built-in adapters:
    AriaAdapter          connects to the Aria analytics pipeline
    CodeSentinelAdapter  connects to the CodeSentinel review pipeline

Writing your own:
    class MyAdapter(AgentAdapter):
        name = "my_agent"

        async def run(self, input: dict) -> dict:
            result = await my_pipeline(input["question"])
            return {"answer": result}

    verdict run --suite my_suite.json --target my_agent
"""

from abc import ABC, abstractmethod


class AgentAdapter(ABC):
    """
    Abstract base class for all agent adapters.

    The framework calls run() for each test case.
    The adapter calls the agent system and returns its output as a dict.
    The dict is passed directly to the evaluators.
    """

    name: str = "base"

    @abstractmethod
    async def run(self, input: dict) -> dict:
        """
        Run the agent on a single input and return its output.

        Args:
            input: the test case input dict
                   e.g. {"question": "...", "db_path": "..."}

        Returns:
            dict with agent output
            e.g. {"final_answer": "...", "selected_agents": [...], "traces": [...]}

        Raises:
            Exception if the agent fails — Runner handles this gracefully
        """
        ...

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(name={self.name!r})"


# ── Registry ──────────────────────────────────────────────────────────────────

_REGISTRY: dict[str, type[AgentAdapter]] = {}


def register(cls: type[AgentAdapter]) -> type[AgentAdapter]:
    """Decorator to register an adapter by name."""
    _REGISTRY[cls.name] = cls
    return cls


def get_adapter(name: str) -> AgentAdapter:
    """
    Get an adapter instance by name.
    Used by the CLI: verdict run --target aria
    """
    if name not in _REGISTRY:
        available = list(_REGISTRY.keys())
        raise ValueError(
            f"Unknown adapter: {name!r}. "
            f"Available: {available}. "
            f"Register yours with @register or pass an adapter instance directly."
        )
    return _REGISTRY[name]()


def list_adapters() -> list[str]:
    """List all registered adapter names."""
    return list(_REGISTRY.keys())