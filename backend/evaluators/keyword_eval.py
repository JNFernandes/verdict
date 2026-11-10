"""
KeywordEvaluator — answer_mentions / answer_excludes as HARD rules, in plain Python.

TextEvaluator passes these keywords to the LLM judge as hints, so "must not mention Paris" is the
judge's opinion. This makes it a rule: every expected word present, every excluded word absent
(case-insensitive). Zero tokens.

    score = (mentions found + excludes absent) / (all mentions + all excludes)
"""

import time

from core.models import EvalResult, TestCase
from evaluators.base import Evaluator
from evaluators.text_eval import _extract_answer


class KeywordEvaluator(Evaluator):
    name = "keywords"

    async def evaluate(self, test_case: TestCase, agent_output: dict) -> EvalResult:
        start = time.time()
        answer = _extract_answer(agent_output).lower()
        mentions, excludes = test_case.expected.answer_mentions, test_case.expected.answer_excludes
        missing = [w for w in mentions if w.lower() not in answer]
        present = [w for w in excludes if w.lower() in answer]
        total = len(mentions) + len(excludes)
        score = round(1 - (len(missing) + len(present)) / total, 4) if total else 1.0
        problems = ([f"missing {missing}"] if missing else []) + ([f"should not mention {present}"] if present else [])
        return EvalResult(
            evaluator   = self.name,
            score       = score,
            passed      = self.passes(score),
            metrics     = {"missing": missing, "forbidden_present": present, "tokens": 0},
            reasoning   = "; ".join(problems) or "all keyword rules respected",
            duration_ms = int((time.time() - start) * 1000),
        )
