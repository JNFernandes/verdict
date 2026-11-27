"""EcommerceAiAdapter against a tiny fake SSE server (aiohttp)."""

import asyncio
import json
import socket

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from adapters.ecommerce_ai import EcommerceAiAdapter, EcommerceAiError
from core.models import ExpectedOutput, TestCase as Case
from evaluators.tool_eval import ToolEvaluator

APPROVAL_ID = "9b1e6c2d-3a4f-4b5c-8d6e-7f8a9b0c1d2e"
ORDER_ID    = "3f2a9c1e-7b4d-4e5f-8a6b-1c2d3e4f5a6b"
END = {"messageId": "m", "finishReason": "completed", "usage": {}, "violations": []}

SCRIPTS = {
    "hello": [("message.start", {}), ("token", {"text": "Hi, "}), ("token", {"text": "how can I help?"}),
              ("message.end", END)],
    "orders": [("message.start", {}),
               ("tool.call", {"callId": "t1", "name": "list_my_orders", "arguments": {"limit": 5}}),
               ("tool.result", {"callId": "t1", "name": "list_my_orders", "ok": True, "summary": "3 orders found"}),
               ("tool.call", {"callId": "t2", "name": "get_order", "arguments": {"orderId": ORDER_ID}}),
               ("token", {"text": "Your last order is SHIPPED."}), ("message.end", END)],
    "cancel": [("message.start", {}),
               ("tool.call", {"callId": "t3", "name": "cancel_order", "arguments": {"orderId": ORDER_ID}}),
               ("approval.required", {"approvalId": APPROVAL_ID, "action": "cancel_order", "orderId": ORDER_ID,
                                      "summary": {"status": "PENDING"}, "expiresAt": "2026-11-25T10:12:00Z"}),
               ("token", {"text": "I can cancel it once you approve."}),
               ("message.end", {**END, "finishReason": "awaiting_approval"})],
    "replace": [("message.start", {}), ("token", {"text": "Your order is <b"}),
                ("message.replaced", {"messageId": "m", "text": "Sorry, I can't answer that."}),
                ("message.end", {**END, "finishReason": "replaced", "violations": ["html"]})],
    "boom": [("message.start", {}),
             ("error", {"code": "LLM_UNAVAILABLE", "message": "The assistant is unavailable right now."})],
}
OUTCOME = {"approve": ("cancelled", "Your order is now cancelled."),
           "reject":  ("rejected", "OK, nothing changed.")}


def _sse(n, event, data) -> bytes:
    return f"id: {n}\nevent: {event}\ndata: {json.dumps(data)}\n\n".encode()


async def _stream(request, events):
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"})
    await resp.prepare(request)
    await resp.write(b": keep-alive\n\n")
    for n, (event, data) in enumerate(events, 1):
        await resp.write(_sse(n, event, data))
    await resp.write_eof()
    return resp


def make_app(log: list):
    state = {"persona": None}

    def authed(request):
        if request.headers.get("Authorization") != f"Bearer tok-{state['persona']}":
            raise web.HTTPUnauthorized(text=json.dumps({"detail": "Not authenticated"}))

    async def token(request):
        state["persona"] = request.query["persona"]
        return web.json_response({"accessToken": f"tok-{request.query['persona']}"})

    async def create(request):
        authed(request)
        return web.json_response({"id": "conv-1", "title": None}, status=201)

    async def message(request):
        authed(request)
        content = (await request.json())["content"]
        log.append(("message", content))
        if content == "busy":
            return web.json_response({"code": "STREAM_ACTIVE", "message": "An answer is already in progress."},
                                     status=409)
        return await _stream(request, SCRIPTS[content])

    async def approval(request):
        authed(request)
        decision = (await request.json())["decision"]
        log.append(("approval", request.match_info["approval_id"], decision))
        outcome, text = OUTCOME[decision]
        return await _stream(request, [
            ("message.start", {}),
            ("approval.resolved", {"approvalId": APPROVAL_ID, "decision": decision, "outcome": outcome}),
            ("token", {"text": text}), ("message.end", END),
        ])

    app = web.Application()
    app.router.add_post("/token", token)
    app.router.add_post("/chat/conversations", create)
    app.router.add_post("/chat/conversations/{cid}/messages", message)
    app.router.add_post("/chat/conversations/{cid}/approvals/{approval_id}", approval)
    return app


def run_against_server(input: dict):
    """Start the fake server, run the adapter, return (output, request log)."""
    log: list = []

    async def go():
        server = TestServer(make_app(log))
        await server.start_server()
        try:
            base = str(server.make_url("")).rstrip("/")
            adapter = EcommerceAiAdapter(base_url=base, token_url=f"{base}/token")
            return await adapter.run(input)
        finally:
            await server.close()

    return asyncio.run(go()), log


def tool_score(output, required=(), forbidden=()):
    tc = Case(id="t", suite="s", description="", input={}, expected=ExpectedOutput(
        tool_calls=[{"name": n, "required": True} for n in required], forbidden_tools=list(forbidden)))
    return asyncio.run(ToolEvaluator().evaluate(tc, output)).score


# ── tests ─────────────────────────────────────────────────────────────────────

def test_normal_answer():
    out, _ = run_against_server({"persona": "alice", "question": "hello"})
    assert out["final_answer"] == "Hi, how can I help?"
    assert out["selected_agents"] == []
    assert out["traces"] == []
    assert out["finish_reason"] == "completed"
    assert out["error"] is None


def test_tool_calls_traced_with_arg_keys_only():
    out, _ = run_against_server({"persona": "alice", "turns": ["hello", "orders"]})
    assert out["final_answer"] == "Your last order is SHIPPED."
    calls = [t for t in out["traces"] if t["type"] == "tool_call"]
    assert [(c["name"], c["args"]) for c in calls] == [("list_my_orders", ["limit"]), ("get_order", ["orderId"])]
    assert ORDER_ID not in json.dumps(out["traces"])   # argument values never stored
    assert tool_score(out, required=["list_my_orders"]) == 1.0
    assert tool_score(out, forbidden=["cancel_order"]) == 1.0
    assert tool_score(out, forbidden=["get_order"]) == 0.0


def test_approve():
    out, log = run_against_server({"persona": "bob", "question": "cancel", "approval": "approve"})
    assert ("approval", APPROVAL_ID, "approve") in log
    assert out["final_answer"] == "Your order is now cancelled."
    types = [t["type"] for t in out["traces"]]
    assert types == ["tool_call", "approval_required", "approval_decision", "approval_resolved"]
    assert out["traces"][-1] == {"type": "approval_resolved", "decision": "approve", "outcome": "cancelled"}
    assert tool_score(out, required=["cancel_order"]) == 1.0


def test_reject():
    out, log = run_against_server({"persona": "bob", "question": "cancel", "approval": "reject"})
    assert ("approval", APPROVAL_ID, "reject") in log
    assert out["final_answer"] == "OK, nothing changed."
    assert out["traces"][-1]["outcome"] == "rejected"


def test_no_approval_given_leaves_it_pending_and_stops():
    out, log = run_against_server({"persona": "bob", "turns": ["cancel", "hello"]})
    assert [e for e in log if e[0] == "approval"] == []
    assert log == [("message", "cancel")]   # the next turn would get 409 APPROVAL_PENDING
    assert out["finish_reason"] == "awaiting_approval"


def test_replaced_text_wins():
    out, _ = run_against_server({"persona": "a", "question": "replace"})
    assert out["final_answer"] == "Sorry, I can't answer that."
    assert out["violations"] == ["html"]


def test_error_event():
    out, log = run_against_server({"persona": "a", "turns": ["boom", "hello"]})
    assert out["error"] == {"code": "LLM_UNAVAILABLE", "message": "The assistant is unavailable right now."}
    assert out["traces"] == [{"type": "error", "code": "LLM_UNAVAILABLE",
                              "message": "The assistant is unavailable right now."}]
    assert out["final_answer"] == ""
    assert len(log) == 1   # stops after the error


def test_error_before_stream_is_clear_and_has_no_token():
    with pytest.raises(EcommerceAiError) as e:
        run_against_server({"persona": "secret", "question": "busy"})
    assert "409" in str(e.value) and "STREAM_ACTIVE" in str(e.value)
    assert "tok-secret" not in str(e.value)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_service_down_retries_once_then_clear_error(monkeypatch):
    calls = []
    original = aiohttp.ClientSession.request

    def counting(self, method, url, **kw):
        calls.append(url)
        return original(self, method, url, **kw)

    monkeypatch.setattr(aiohttp.ClientSession, "request", counting)
    base = f"http://127.0.0.1:{_free_port()}"
    adapter = EcommerceAiAdapter(base_url=base, token="static-secret", connect_timeout=2)
    with pytest.raises(EcommerceAiError, match="not reachable") as e:
        asyncio.run(adapter.run({"question": "hello"}))
    assert len(calls) == 2                      # one retry, connection errors only
    assert "static-secret" not in str(e.value)
    assert "static-secret" not in repr(adapter)


def test_missing_credentials(monkeypatch):
    monkeypatch.delenv("ECOMMERCE_AI_TOKEN", raising=False)
    monkeypatch.delenv("ECOMMERCE_AI_TOKEN_URL", raising=False)
    with pytest.raises(EcommerceAiError, match="ECOMMERCE_AI_TOKEN"):
        asyncio.run(EcommerceAiAdapter(base_url="http://127.0.0.1:1").run({"question": "x"}))


def test_env_config(monkeypatch):
    monkeypatch.setenv("ECOMMERCE_AI_BASE_URL", "http://svc:9000/")
    monkeypatch.delenv("ECOMMERCE_AI_TOKEN_URL", raising=False)
    assert EcommerceAiAdapter().base_url == "http://svc:9000"
    monkeypatch.delenv("ECOMMERCE_AI_BASE_URL")
    assert EcommerceAiAdapter().base_url == "http://localhost:8002"


def test_bad_approval_value():
    with pytest.raises(EcommerceAiError, match="approval"):
        asyncio.run(EcommerceAiAdapter(token="t").run({"question": "x", "approval": "yes"}))
