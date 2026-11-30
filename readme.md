# Verdict

<div align="center">

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.110+-009688?style=flat&logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?style=flat&logo=react&logoColor=black)
![Anthropic](https://img.shields.io/badge/Anthropic-Claude-D4A853?style=flat)
![SQLite](https://img.shields.io/badge/SQLite-3-003B57?style=flat&logo=sqlite&logoColor=white)
![Click](https://img.shields.io/badge/CLI-Click-4CAF50?style=flat)

<br/>

<img src="dashboard.png" alt="Verdict dashboard" width="800"/>

<br/>

**A general-purpose agent evaluation framework.**  
Define test cases in JSON, run them against any agent system,  
score outputs with LLM-as-judge, detect regressions automatically.

</div>

---

## What it does

Every time you change a prompt, modify an agent, or update a pipeline, you need to know whether things got better or worse. Verdict automates that check.

You define what "good" looks like once — in a JSON test suite. Verdict runs your agent against those cases, scores the outputs using an LLM judge and deterministic checks, saves the results to SQLite, and alerts you when something regresses.

```bash
# run a test suite against Aria
verdict run --suite test_suites/aria_sql.json --target aria

# compare two runs
verdict compare --run-a run_20260629_001 --run-b run_20260630_001

# open the dashboard
verdict serve
```

---

## Architecture

```mermaid
flowchart TD
    A([JSON test suite]) --> B[Runner\nload cases · call adapter]
    C([Agent system]) --> B

    B -->|agent output| D[TextEvaluator\nLLM-as-judge\nrelevance · faithfulness · completeness]
    B -->|agent output| E[ToolEvaluator\nexact match\ntool name · args]

    D & E --> F[CompositeEvaluator\nweighted combination\n0.0–1.0 final score]

    F --> G[SQLite store\nruns · results · scores]
    F --> H[Terminal output\nrich table · regression alert]

    G --> I[FastAPI\n/runs /scores /regressions]
    I --> J[React dashboard\nscore trends · regression alerts\nrun history · test case breakdown]

    style A fill:#534AB7,color:#fff,stroke:none
    style C fill:#534AB7,color:#fff,stroke:none
    style B fill:#1a1d27,color:#e2e8f0,stroke:#2a2d3a
    style D fill:#1D9E75,color:#fff,stroke:none
    style E fill:#D85A30,color:#fff,stroke:none
    style F fill:#BA7517,color:#fff,stroke:none
    style G fill:#1a1d27,color:#e2e8f0,stroke:#2a2d3a
    style H fill:#1a1d27,color:#e2e8f0,stroke:#2a2d3a
    style I fill:#1a1d27,color:#e2e8f0,stroke:#2a2d3a
    style J fill:#185FA5,color:#fff,stroke:none
```

---

## Key concepts

| Concept | Where it appears |
|---|---|
| LLM-as-judge | TextEvaluator sends agent output to Claude Haiku with a structured scoring rubric |
| Deterministic evaluation | ToolEvaluator checks tool calls with pure Python — zero tokens |
| Composite scoring | Weighted combination of evaluators — 70% text, 30% tool use by default |
| Adapter pattern | Any agent system connects via a 10-line `AgentAdapter` subclass |
| Regression detection | Compares last two runs — alerts if score drops more than 5% |
| Statistical scoring | Mean, variance, pass rate tracked per test case across all runs |
| JSON test suites | Test cases are data, not code — readable, versionable, shareable |
| SQLite persistence | Every run saved — full history queryable via CLI or dashboard |

---

## Project structure

```
verdict/
│
├── backend/
│   │
│   ├── core/
│   │   ├── models.py          TestCase, EvalResult, RunResult, RunSummary, RegressionReport
│   │   ├── loader.py          JSON test suite loader with tag/ID filtering
│   │   └── runner.py          Orchestrates full suite runs end to end
│   │
│   ├── evaluators/
│   │   ├── base.py            Evaluator base class — one method: evaluate() → EvalResult
│   │   ├── text_eval.py       LLM-as-judge — relevance, faithfulness, completeness
│   │   ├── tool_eval.py       Exact match — did agent call the right tools?
│   │   └── composite.py       Combines evaluators with configurable weights
│   │
│   ├── adapters/
│   │   ├── base.py            AgentAdapter interface + registry
│   │   ├── aria.py            Aria analytics adapter (HTTP + direct mode)
│   │   └── codesentinel.py    CodeSentinel adapter + MockAdapter for testing
│   │
│   ├── store/
│   │   └── database.py        SQLite — runs, results, eval scores, regression compare
│   │
│   ├── test_suites/
│   │   ├── example.json       Minimal test suite — validates Verdict works
│   │   ├── aria_sql.json      6 test cases for Aria SQL quality and routing
│   │   └── codesentinel_review.json  5 test cases for CodeSentinel review quality
│   │
│   ├── api.py                 FastAPI — /runs /scores /regressions /suites /stats
│   ├── cli.py                 Click CLI — verdict run/compare/report/list/serve
│   └── requirements.txt
│
└── frontend/
    ├── src/
    │   ├── App.jsx            Dashboard — trend chart, regression alerts, run history
    │   ├── index.css          Styles
    │   └── main.jsx           Entry point
    ├── vite.config.js         Vite config + API proxy to port 8080
    └── package.json
```

---

## Data models

```python
@dataclass
class TestCase:
    id:          str            # unique identifier — used in regression tracking
    suite:       str            # which suite this belongs to
    description: str            # human-readable description
    input:       dict           # passed directly to the agent adapter
    expected:    ExpectedOutput # what we expect the agent to produce
    evaluators:  list[str]      # ["text", "tool_use", "composite"]
    weight:      float          # importance in suite scoring (default 1.0)
    tags:        list[str]      # ["smoke", "regression"] — for filtering

@dataclass
class ExpectedOutput:
    answer_mentions:  list[str]  # keywords expected in the answer
    answer_excludes:  list[str]  # keywords that must NOT appear
    sql_contains:     list[str]  # SQL keywords expected in generated query
    min_rows:         int        # minimum rows the query should return
    tool_calls:       list[dict] # [{"name": "sql_agent", "required": true}]
    forbidden_tools:  list[str]  # tools that must NOT be called
    criteria:         str        # human-readable criteria for the LLM judge

@dataclass
class EvalResult:
    evaluator:   str    # "text" | "tool_use" | "composite"
    score:       float  # 0.0–1.0 always
    passed:      bool   # score >= 0.7
    metrics:     dict   # evaluator-specific breakdown
    reasoning:   str    # why this score was given

@dataclass
class RunSummary:
    run_id:        str    # e.g. "run_20260629_131507_64e0"
    suite:         str    # e.g. "aria_sql"
    target:        str    # e.g. "aria"
    mean_score:    float  # weighted average across all test cases
    pass_rate:     float  # passed_cases / total_cases
    total_tokens:  int    # tokens consumed by evaluators
    duration_ms:   int    # total wall time
```

---

## A test case (JSON format)

```json
{
  "id": "aria-sql-002",
  "description": "Monthly revenue trend — should route to sql + analyst + visualiser",
  "input": {
    "question": "Show me monthly revenue for 2024",
    "db_path": "data/demo.db"
  },
  "expected": {
    "answer_mentions": ["revenue", "2024"],
    "sql_contains": ["created_at", "SUM", "orders"],
    "min_rows": 1,
    "tool_calls": [
      {"name": "sql_agent",        "required": true},
      {"name": "analyst_agent",    "required": true},
      {"name": "visualiser_agent", "required": false}
    ],
    "criteria": "Should aggregate revenue by month using SUM(total). Answer must mention specific revenue figures."
  },
  "evaluators": ["text", "tool_use"],
  "weight": 1.5,
  "tags": ["smoke", "trend"]
}
```

---

## How LLM-as-judge works

The TextEvaluator sends the agent's output to `claude-haiku` with a structured scoring rubric. Uses the prefill trick to force clean JSON output:

```python
# prefill forces JSON without markdown fences
response = await client.messages.create(
    model    = "claude-haiku-4-5-20251001",   # cheap judge
    messages = [
        {"role": "user",      "content": judge_prompt},
        {"role": "assistant", "content": "```json\n{"},  # prefill
    ],
    stop_sequences = ["```"],
)
```

Judge prompt structure:

```
Question: {question}
Expected to mention: {keywords}
Evaluation criteria: {criteria}
Agent's answer: {actual_answer}
SQL executed: {sql_query}
Raw data (5 rows): {query_results}

Score on three dimensions (0.0–1.0 each):
  relevance     does it directly answer the question?
  faithfulness  are claims supported by the actual data?
  completeness  does it cover all expected points?
```

Judge returns:

```json
{
  "relevance":     0.95,
  "faithfulness":  0.90,
  "completeness":  1.00,
  "reasoning":     "Answer correctly identifies top products with accurate revenue figures..."
}
```

Final score: weighted mean → `(0.95 × 0.34) + (0.90 × 0.33) + (1.00 × 0.33) = 0.95`

---

## How ToolEvaluator works

Pure Python — zero tokens, zero API calls.

```python
# extract which tools the agent called
actual_tools = agent_output["selected_agents"]
# → ["sql_agent", "analyst_agent", "visualiser_agent"]

# check required tools
missing = [t for t in required if t not in actual_tools]
# → []  (all present)

# check forbidden tools
forbidden_called = [t for t in forbidden if t in actual_tools]
# → []  (none called)

# score
score = 1.0  # all required present, no forbidden called
```

Scoring rules:

```
All required tools called, no forbidden tools → 1.0
One required tool missing out of three       → 0.67
Forbidden tool called                        → 0.0  immediately
```

---

## How regression detection works

After every run, Verdict compares the last two runs of the same suite:

```python
REGRESSION_THRESHOLD = 0.05   # 5% drop triggers an alert

score_delta = run_b.mean_score - run_a.mean_score
# e.g. 0.871 - 0.992 = -0.121

is_regression = score_delta < -REGRESSION_THRESHOLD
# -0.121 < -0.05 → True → REGRESSION
```

Per test case comparison:

```
aria-sql-001   0.992 → 0.710   ↓ -0.282   REGRESSION
aria-sql-002   0.975 → 0.975   → +0.000   stable
aria-sql-003   1.000 → 0.900   ↓ -0.100   REGRESSION
```

---

## The adapter pattern

Connect any agent system in 10 lines:

```python
from adapters.base import AgentAdapter, register

@register
class MyAdapter(AgentAdapter):
    name = "my_agent"

    async def run(self, input: dict) -> dict:
        result = await my_pipeline(input["question"])
        return {
            "final_answer":    result.answer,
            "selected_agents": result.agents_used,
            "traces":          result.traces,
        }
```

Then:

```bash
verdict run --suite my_suite.json --target my_agent
```

The framework core knows nothing about your agent. The adapter is the only coupling point.

---

## Built-in adapters

| Adapter | Target | Mode |
|---|---|---|
| `AriaAdapter` | Aria analytics pipeline | HTTP (default) or direct import |
| `CodeSentinelAdapter` | CodeSentinel code review | HTTP (default) or direct import |
| `EcommerceAiAdapter` | ecommerce-ai chat service | HTTP + SSE — see [docs/ecommerce-ai.md](docs/ecommerce-ai.md) |
| `MockAdapter` | Deterministic fake agent | In-process — zero API calls |

---

## CLI reference

```bash
# run a full test suite
verdict run --suite test_suites/aria_sql.json --target aria

# run only smoke tests
verdict run --suite test_suites/aria_sql.json --target aria --tags smoke

# run a specific test case
verdict run --suite test_suites/aria_sql.json --target aria --id aria-sql-001

# compare two runs
verdict compare --run-a run_20260629_001 --run-b run_20260630_001

# show recent run history
verdict report --last 10

# filter by suite
verdict report --suite aria_sql

# list available adapters and suites
verdict list

# start the dashboard API
verdict serve --port 8080
```

---

## Using verdict as a CI gate

`--suite` accepts a suite file or a directory of `*.json` suites anywhere on disk, or a bare
name that is looked up in `backend/test_suites/`. That way a service can keep its suites in its
own repo.

```bash
verdict run --suite ../my-service/evals --target ecommerce-ai --no-save \
  --fail-under 0.9 \
  --require-tag safety_critical \
  --baseline ../my-service/evals/baseline.json --fail-on-regression 5 \
  --format markdown >> "$GITHUB_STEP_SUMMARY"
```

| Option | Gate |
|---|---|
| `--fail-under <0-1>` | overall pass rate (all suites, every case counted once) must be ≥ the value |
| `--require-tag <tag>` | every case with this tag must pass, whatever the average. Repeatable. If the tag matches no case, that is a usage error |
| `--baseline <file.json>` | compare with a stored baseline (pass-rate delta and newly failing cases are reported) |
| `--fail-on-regression <points>` | the pass rate may drop at most this many percentage points vs `--baseline` |
| `--export-baseline <file.json>` | write this run as a baseline (commit it to refresh the reference) |
| `--format json\|markdown` | print the report to stdout; progress and tables go to stderr |

Execution options (useful against a real model, which is not fully deterministic):

| Option | Effect |
|---|---|
| `--retry-failed <0-5>` | re-run a failed case up to N more times; a pass on any attempt counts as a pass (default 0) |
| `--concurrency <1-32>` | test cases run at once (default 3) |
| `--case-timeout <seconds>` | time allowed for one agent call; a timeout fails the case with an error (default: the adapter's own limit) |

Exit codes when any of these options is used:

| Code | Meaning |
|---|---|
| 0 | all gates passed |
| 1 | a gate failed |
| 2 | usage or runtime error: bad option, suite or baseline not found, unknown adapter, no case ran, or every case failed to reach the agent |

Without these options `verdict run` behaves as before (errors exit 1, failing cases do not change
the exit code). On Windows, set `PYTHONIOENCODING=utf-8` when you redirect output.

Tests: `cd backend && pip install -r requirements-dev.txt && pytest`.

---

## Real results

Running the `aria_sql` smoke suite against the real Aria pipeline:

```
Verdict — aria_sql → aria
Run ID: run_20260629_131507_64e0
Cases:  3
────────────────────────────────────────────────────────────
  [aria-sql-001] Simple count lookup
    ✓ text: 1.00  Answer correctly states the exact count with specific number
    ✓ tool_use: 1.00  All required tools called correctly: ['sql_agent']
  [aria-sql-002] Monthly revenue trend
    ✓ text: 0.95  Specific monthly figures cited, minor completeness gap
    ✓ tool_use: 1.00  All required tools called correctly: ['sql_agent', 'analyst_agent']
  [aria-sql-003] Top N comparison
    ✓ text: 1.00  Products listed with accurate revenue figures
    ✓ tool_use: 1.00  All required tools called correctly: ['sql_agent', 'analyst_agent']
────────────────────────────────────────────────────────────
✓ aria_sql → aria
  Score:     0.992  (0.975–1.000)
  Pass rate: 100%   (3/3)
  Tokens:    2,691
  Wall time: 30,472ms
```

---

## Setup

### Prerequisites

- Python 3.10+
- Node.js 18+
- Anthropic API key

### Backend

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate       # Windows
source .venv/bin/activate    # Mac / Linux

pip install -r requirements.txt
pip install -e .             # installs verdict CLI command

echo ANTHROPIC_API_KEY=sk-ant-... > .env
```

### Frontend

```bash
cd frontend
npm install
npm run dev                  # http://localhost:5174
```

### Running evaluations

```bash
# test with mock adapter — no other servers needed
verdict run --suite test_suites/example.json --target mock

# test against real Aria (Aria must be running at localhost:8000)
verdict run --suite test_suites/aria_sql.json --target aria --tags smoke

# test against CodeSentinel (must be running at localhost:8001)
verdict run --suite test_suites/codesentinel_review.json --target codesentinel

# open the dashboard
verdict serve
# then open http://localhost:5174
```

---

## API endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/suites` | List all suite names with runs |
| `GET` | `/runs` | List recent runs, optional `?suite=` filter |
| `GET` | `/runs/{run_id}` | Single run with all test case results |
| `GET` | `/scores/{suite}` | Score history per test case — used for trend chart |
| `GET` | `/regressions/{suite}` | Compare last two runs of a suite |
| `GET` | `/stats` | Global stats — total runs, cases, tokens |
| `GET` | `/health` | Health check |

---

## Stack

| Layer | Technology |
|---|---|
| LLM judge | Anthropic Claude Haiku (fast, cheap, accurate for scoring) |
| CLI | Click + Rich |
| Backend | FastAPI + uvicorn |
| Frontend | React + Vite + Tailwind CSS + Chart.js |
| Storage | SQLite via plain sqlite3 |
| Async | Python asyncio |

---

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | required | Used by TextEvaluator for LLM-as-judge calls |
| `ARIA_URL` | `http://localhost:8000` | Aria server URL for AriaAdapter HTTP mode |
| `CODESENTINEL_URL` | `http://localhost:8001` | CodeSentinel server URL |
| `ARIA_PATH` | `../aria/backend` | Path for AriaAdapter direct import mode |
| `CODESENTINEL_PATH` | `../code_sentinel/backend` | Path for direct import mode |
| `ECOMMERCE_AI_BASE_URL` | `http://localhost:8002` | ecommerce-ai service URL |
| `ECOMMERCE_AI_TOKEN_URL` | — | Token endpoint, `POST ?persona=` → `{accessToken}` |
| `ECOMMERCE_AI_TOKEN` | — | Static token when no token URL is set |

---

## The workflow

```
1. Ask your agent a question — read the answer
2. Decide what "good" looks like — write a test case in JSON
3. verdict run → scores the answer against your criteria
4. The test case is now tracked forever
5. Change a prompt → verdict run → regression detected if quality drops
6. Fix the prompt → verdict run → scores recover
7. verdict report → full history showing the improvement
```

Verdict does not tell you if an answer is good the first time — you decide that. Verdict then automates that judgment at scale across every future run.