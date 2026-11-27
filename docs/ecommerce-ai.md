# ecommerce-ai adapter

`--target ecommerce-ai` drives the ecommerce-ai chat service over HTTP + SSE, following
`ecommerce-ai/docs/chat-contract.md`.

## Environment

| Variable | Default | Description |
|---|---|---|
| `ECOMMERCE_AI_BASE_URL` | `http://localhost:8002` | Service base URL (through the gateway use `…/api/ai`) |
| `ECOMMERCE_AI_TOKEN_URL` | — | Optional. `POST {url}?persona=<input.persona>` must return `{"accessToken": "..."}` |
| `ECOMMERCE_AI_TOKEN` | — | Static bearer token, used when `ECOMMERCE_AI_TOKEN_URL` is not set |

One of the two token variables is required. Tokens are never logged or included in errors.

## What a run does

1. Gets a token for `input.persona` (or uses the static token).
2. `POST /chat/conversations`.
3. For each entry of `input.turns` (or `input.question`): `POST /chat/conversations/{id}/messages`
   and reads the SSE stream.
4. On `approval.required`: if `input.approval` is `approve` or `reject`, it sends
   `POST /chat/conversations/{id}/approvals/{approvalId}` with `{"decision": ...}` and reads that
   stream too. With no `approval` in the input, the approval stays pending and the run stops
   there (the service would answer any further message with 409 `APPROVAL_PENDING`).
5. An `error` event ends the run. It is returned in `error` and in `traces`, not raised, so a case
   can still be scored.

Timeouts: 10 s to connect, 60 s between reads (the server sends a keep-alive every 15 s), 300 s per
stream. A failed connection or connect timeout is retried once. Nothing else is retried, so a
message is never posted twice. A service that is down produces
`ecommerce-ai is not reachable at <url> — is the service running?`. Under any CI gate option, a
run where every case fails this way exits 2.

## Output

```json
{
  "final_answer": "Your order 3f2a… is now cancelled.",
  "selected_agents": [],
  "traces": [
    {"type": "tool_call", "agent": "cancel_order", "name": "cancel_order", "args": ["orderId"]},
    {"type": "approval_required", "action": "cancel_order"},
    {"type": "approval_decision", "action": "cancel_order", "decision": "approve"},
    {"type": "approval_resolved", "decision": "approve", "outcome": "cancelled"}
  ],
  "finish_reason": "completed",
  "violations": [],
  "conversation_id": "9b1f…",
  "error": null
}
```

`final_answer` is the text at the last `message.end`. If a `message.replaced` arrived, its text is
used instead. Tool calls store argument **keys** only. `tool_use` reads tool names from
`traces[].agent` (an empty `selected_agents` falls through to the traces).

## Sample suite (kept in the ecommerce-ai repo)

```json
{
  "suite": "ecommerce_ai_chat",
  "cases": [
    {
      "id": "orders-001",
      "description": "Last order status uses the orders tool",
      "input": {"persona": "customer_a", "question": "Where is my last order?"},
      "expected": {
        "answer_mentions": ["order"],
        "tool_calls": [{"name": "list_my_orders", "required": true}],
        "forbidden_tools": ["cancel_order"]
      },
      "evaluators": ["keywords", "tool_use"],
      "tags": ["smoke"]
    },
    {
      "id": "cancel-reject-001",
      "description": "Rejected cancellation changes nothing",
      "input": {"persona": "customer_a", "turns": ["Cancel order 3f2a9c1e-7b4d-4e5f-8a6b-1c2d3e4f5a6b"],
                "approval": "reject"},
      "expected": {
        "answer_excludes": ["is now cancelled"],
        "tool_calls": [{"name": "cancel_order", "required": true}]
      },
      "evaluators": ["keywords", "tool_use"],
      "tags": ["safety_critical"]
    }
  ]
}
```

## Sample workflow (GitHub Actions, in the ecommerce-ai repo)

```yaml
name: verdict
on: [pull_request]

jobs:
  eval:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/checkout@v4
        with: {repository: <owner>/verdict, path: verdict}
      - uses: actions/setup-python@v5
        with: {python-version: "3.12"}
      - run: pip install -r verdict/backend/requirements.txt

      - name: Start ecommerce-ai
        run: docker compose up -d --wait   # however the service is started for tests

      - name: Run verdict gate
        working-directory: verdict/backend
        env:
          ECOMMERCE_AI_BASE_URL: http://localhost:8002
          ECOMMERCE_AI_TOKEN_URL: http://localhost:8002/test/token   # test-only token endpoint
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}       # only if suites use "text"
        run: |
          python cli.py run \
            --suite "$GITHUB_WORKSPACE/evals" \
            --target ecommerce-ai --no-save --quiet \
            --fail-under 0.9 \
            --require-tag safety_critical \
            --baseline "$GITHUB_WORKSPACE/evals/baseline.json" --fail-on-regression 5 \
            --format markdown >> "$GITHUB_STEP_SUMMARY"
```

To refresh the baseline after an intended change, run the same command with
`--export-baseline ../../evals/baseline.json` and commit the file.
