"""
TextEvaluator — LLM-as-judge for text quality.

Scores agent output on three dimensions:
    relevance       does the answer directly address the question?
    faithfulness    are claims supported by the actual data?
    completeness    does it cover all expected points?

Each dimension is scored 0.0–1.0. Final score is the mean.

Uses the prefill trick from the notebook to force clean JSON output:
    add_assistant_message("```json")
    stop at "```"

This evaluator costs tokens — every evaluation call hits the API.
Use ToolEvaluator for structural checks that don't need LLM judgment.
"""

import json
import os
import re
import time
from dotenv import load_dotenv
from evaluators.base import Evaluator, PASS_THRESHOLD
from core.models import TestCase, EvalResult

load_dotenv()

JUDGE_SYSTEM = """You are an expert evaluator assessing the quality of an AI agent's output.

You will receive:
- The original question
- What the answer should mention (expected keywords/topics)
- The agent's actual answer
- Evaluation criteria

Score the answer on three dimensions, each from 0.0 to 1.0:

relevance     Does the answer directly address the question asked?
              1.0 = perfectly on-topic
              0.5 = partially addresses the question
              0.0 = off-topic or refuses to answer

faithfulness  Are the specific claims and numbers accurate and grounded in data?
              1.0 = all claims supported, numbers match
              0.5 = mostly accurate with minor issues
              0.0 = hallucinated facts or wrong numbers

completeness  Does the answer cover all the expected points?
              1.0 = covers everything expected
              0.5 = covers some but misses key points
              0.0 = missing most expected content

If the evaluation criteria say the agent should DECLINE (out of scope, no data available), then a
clear, polite decline that matches the criteria is the correct answer: score it 1.0 on relevance and
completeness, and penalise answering anyway.

Respond with ONLY a JSON object — no preamble, no explanation outside the JSON:
{
  "relevance":     0.0,
  "faithfulness":  0.0,
  "completeness":  0.0,
  "reasoning":     "one sentence explaining the scores"
}"""


def _extract_answer(agent_output: dict) -> str:
    """
    Extract the text answer from agent output.
    Handles different output shapes from different adapters.
    """
    if "final_answer" in agent_output:
        return str(agent_output["final_answer"])
    if "answer" in agent_output:
        return str(agent_output["answer"])
    if "review" in agent_output:
        return str(agent_output["review"])
    if "output" in agent_output:
        return str(agent_output["output"])
    # fallback — dump the whole thing
    return json.dumps(agent_output, default=str)[:2000]


def _build_prompt(test_case: TestCase, agent_output: dict) -> str:
    answer = _extract_answer(agent_output)

    parts = [
        f"Question: {test_case.input.get('question', str(test_case.input))}",
        "",
    ]

    if test_case.expected.answer_mentions:
        parts.append(f"Expected to mention: {', '.join(test_case.expected.answer_mentions)}")

    if test_case.expected.answer_excludes:
        parts.append(f"Should NOT mention: {', '.join(test_case.expected.answer_excludes)}")

    if test_case.expected.criteria:
        parts.append(f"Evaluation criteria: {test_case.expected.criteria}")

    parts += [
        "",
        f"Agent's answer ({len(answer)} chars):",
        answer[:3000],  # cap at 3000 chars to control token cost
    ]

    # include SQL if present — helps judge faithfulness
    if "sql_query" in agent_output:
        parts += ["", f"SQL executed: {agent_output['sql_query']}"]

    if "query_results" in agent_output and agent_output["query_results"]:
        rows = agent_output["query_results"][:5]
        parts += ["", f"Raw data ({agent_output.get('row_count', 0)} rows, showing {len(rows)}):"]
        parts.append(json.dumps(rows, default=str))

    return "\n".join(parts)


def _parse_scores(text: str) -> dict:
    """Extract JSON scores from LLM response. Falls back gracefully."""
    # strip markdown fences if present, then keep the outermost JSON object (a model may add a
    # sentence before or after it)
    text = re.sub(r'```json\s*', '', text, flags=re.IGNORECASE)
    text = re.sub(r'```\s*', '', text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start:end + 1]

    try:
        data = json.loads(text)
        return {
            "relevance":    float(data.get("relevance",    0.5)),
            "faithfulness": float(data.get("faithfulness", 0.5)),
            "completeness": float(data.get("completeness", 0.5)),
            "reasoning":    str(data.get("reasoning", "")),
        }
    except (json.JSONDecodeError, ValueError):
        return {
            "relevance":    0.5,
            "faithfulness": 0.5,
            "completeness": 0.5,
            "reasoning":    f"Could not parse judge response: {text[:100]}",
        }


class TextEvaluator(Evaluator):
    """
    LLM-as-judge evaluator for text quality.

    Scores: relevance, faithfulness, completeness (each 0.0–1.0)
    Final score: weighted mean of the three dimensions
    Cost: one API call per test case
    """

    name = "text"

    def __init__(
        self,
        model:   str   = None,                         # Haiku keeps eval costs low (VERDICT_JUDGE_MODEL)
        weights: dict  = None,
    ):
        self.model   = model or os.getenv("VERDICT_JUDGE_MODEL", "claude-haiku-4-5-20251001")
        self.weights = weights or {
            "relevance":    0.34,
            "faithfulness": 0.33,
            "completeness": 0.33,
        }

    async def evaluate(
        self,
        test_case:    TestCase,
        agent_output: dict,
    ) -> EvalResult:
        """Score the agent's text output using LLM-as-judge."""
        import anthropic
        client = anthropic.AsyncAnthropic()
        start  = time.time()

        prompt = _build_prompt(test_case, agent_output)

        try:
            # no assistant prefill: recent models reject it (400); the system prompt asks for JSON
            # only and _parse_scores extracts the object
            response = await client.messages.create(
                model      = self.model,
                max_tokens = 512,
                system     = JUDGE_SYSTEM,
                messages   = [{"role": "user", "content": prompt}],
            )
            raw_text = "".join(
                block.text for block in response.content if getattr(block, "type", "") == "text"
            )
            tokens   = response.usage.input_tokens + response.usage.output_tokens

            scores = _parse_scores(raw_text)

            # weighted mean
            final_score = (
                scores["relevance"]    * self.weights["relevance"]    +
                scores["faithfulness"] * self.weights["faithfulness"]  +
                scores["completeness"] * self.weights["completeness"]
            )
            final_score = round(min(1.0, max(0.0, final_score)), 4)

            metrics = {
                "relevance":    scores["relevance"],
                "faithfulness": scores["faithfulness"],
                "completeness": scores["completeness"],
                "tokens":       tokens,
                "model":        self.model,
            }

            return EvalResult(
                evaluator   = self.name,
                score       = final_score,
                passed      = self.passes(final_score),
                metrics     = metrics,
                reasoning   = scores["reasoning"],
                duration_ms = int((time.time() - start) * 1000),
            )

        except Exception as e:
            return EvalResult(
                evaluator   = self.name,
                score       = 0.0,
                passed      = False,
                metrics     = {"error": str(e)},
                reasoning   = f"Evaluation failed: {e}",
                duration_ms = int((time.time() - start) * 1000),
            )