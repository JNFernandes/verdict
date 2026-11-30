"""TextEvaluator: no assistant prefill (recent models reject it) and tolerant JSON parsing."""

import asyncio
from types import SimpleNamespace

import anthropic

from core.models import ExpectedOutput, TestCase
from evaluators.text_eval import TextEvaluator, _parse_scores

SCORES = '{"relevance": 1.0, "faithfulness": 0.8, "completeness": 0.6, "reasoning": "fine"}'


class _FakeMessages:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        block = SimpleNamespace(type="text", text=self.reply)
        return SimpleNamespace(content=[block], usage=SimpleNamespace(input_tokens=10, output_tokens=5))


def _case():
    return TestCase(
        id="t-1", suite="s", description="d", input={"question": "Where is my order?"},
        expected=ExpectedOutput(criteria="The answer states the order status."),
        evaluators=["text"],
    )


def _evaluate(monkeypatch, reply):
    messages = _FakeMessages(reply)
    monkeypatch.setattr(anthropic, "AsyncAnthropic", lambda: SimpleNamespace(messages=messages))
    result = asyncio.run(TextEvaluator(model="m").evaluate(_case(), {"final_answer": "Shipped."}))
    return result, messages.calls


def test_the_conversation_ends_with_the_user_message(monkeypatch):
    result, calls = _evaluate(monkeypatch, SCORES)
    assert calls[0]["messages"][-1]["role"] == "user"
    assert "stop_sequences" not in calls[0]
    assert result.metrics["relevance"] == 1.0
    assert result.score == round(1.0 * 0.34 + 0.8 * 0.33 + 0.6 * 0.33, 4)


def test_a_json_object_inside_prose_or_fences_is_parsed():
    for text in (f"Here you go:\n{SCORES}\nThanks.", f"```json\n{SCORES}\n```"):
        assert _parse_scores(text)["faithfulness"] == 0.8


def test_an_unparseable_reply_falls_back_to_neutral_scores():
    assert _parse_scores("no json here")["relevance"] == 0.5
