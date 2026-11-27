from evaluators.tool_eval import _extract_tools_called


def test_non_empty_selected_agents_wins_as_before():
    out = {"selected_agents": ["sql_agent"], "traces": [{"agent": "other"}]}
    assert _extract_tools_called(out) == ["sql_agent"]


def test_empty_selected_agents_falls_back_to_traces():
    out = {"selected_agents": [], "traces": [{"agent": "list_my_orders"}, {"type": "error"}]}
    assert _extract_tools_called(out) == ["list_my_orders"]
