"""
EcommerceAiAdapter — connects Verdict to the ecommerce-ai chat service over HTTP + SSE.

Contract: ecommerce-ai/docs/chat-contract.md

Environment:
    ECOMMERCE_AI_BASE_URL   service base URL (default http://localhost:8002)
    ECOMMERCE_AI_TOKEN_URL  optional: POST {url}?persona=<persona> returns {"accessToken": ...}
    ECOMMERCE_AI_TOKEN      static bearer token, used when no token URL is set

Input:
    {
        "persona":  "customer_a",              # passed to the token URL
        "turns":    ["Cancel my last order"],  # or "question": "..." for one turn
        "approval": "approve" | "reject"       # how to answer approval.required (omit: leave pending)
    }

Output:
    final_answer     text of the last message.end (message.replaced text wins over tokens)
    selected_agents  [] — tools are read from traces by ToolEvaluator
    traces           tool calls (name + argument keys only), approvals and errors
    finish_reason, violations, conversation_id, error

Tokens are never logged or put in error messages.
"""

import json
import os

import aiohttp

from adapters.base import AgentAdapter, register

DECISIONS = ("approve", "reject")


class EcommerceAiError(RuntimeError):
    """Raised when the service cannot be reached or rejects a request."""


@register
class EcommerceAiAdapter(AgentAdapter):
    name = "ecommerce-ai"

    def __init__(
        self,
        base_url:        str | None = None,
        token_url:       str | None = None,
        token:           str | None = None,
        connect_timeout: float = 10.0,
        read_timeout:    float = 60.0,    # server sends keep-alive every 15 s
        stream_timeout:  float = 300.0,   # gateway stream limit
    ):
        self.base_url  = (base_url  or os.getenv("ECOMMERCE_AI_BASE_URL", "http://localhost:8002")).rstrip("/")
        self.token_url = token_url or os.getenv("ECOMMERCE_AI_TOKEN_URL") or None
        self._token    = token     or os.getenv("ECOMMERCE_AI_TOKEN") or None
        self.timeout   = aiohttp.ClientTimeout(
            total=stream_timeout, connect=connect_timeout, sock_read=read_timeout,
        )

    def __repr__(self) -> str:   # never expose the token
        return f"EcommerceAiAdapter(base_url={self.base_url!r})"

    # ── public ────────────────────────────────────────────────────────────────

    async def run(self, input: dict) -> dict:
        turns = input.get("turns") or ([input["question"]] if input.get("question") else [])
        if not turns:
            raise EcommerceAiError("ecommerce-ai input needs 'turns' or 'question'")
        decision = input.get("approval")
        if decision is not None and decision not in DECISIONS:
            raise EcommerceAiError(f"'approval' must be one of {DECISIONS}, got {decision!r}")

        state = {
            "final_answer": "", "finish_reason": None, "violations": [],
            "traces": [], "error": None, "pending_approval": None,
        }

        async with aiohttp.ClientSession(timeout=self.timeout) as session:
            token   = await self._get_token(session, input.get("persona"))
            headers = {"Authorization": f"Bearer {token}"}

            conv = await self._request_json(session, "POST", "/chat/conversations", headers, {}, expect=201)
            conv_id = conv["id"]

            for turn in turns:
                await self._stream(session, f"/chat/conversations/{conv_id}/messages",
                                   headers, {"content": turn}, state)
                if state["error"]:
                    break
                approval = state["pending_approval"]
                if approval and decision:
                    state["pending_approval"] = None
                    state["traces"].append({
                        "type": "approval_decision", "action": approval.get("action"),
                        "decision": decision,
                    })
                    await self._stream(
                        session, f"/chat/conversations/{conv_id}/approvals/{approval['approvalId']}",
                        headers, {"decision": decision}, state,
                    )
                    if state["error"]:
                        break
                elif approval:
                    break   # nothing to decide with; further posts would get 409 APPROVAL_PENDING

        return {
            "final_answer":    state["final_answer"],
            "selected_agents": [],
            "traces":          state["traces"],
            "finish_reason":   state["finish_reason"],
            "violations":      state["violations"],
            "conversation_id": conv_id,
            "error":           state["error"],
        }

    # ── auth ──────────────────────────────────────────────────────────────────

    async def _get_token(self, session: aiohttp.ClientSession, persona: str | None) -> str:
        if self.token_url:
            params = {"persona": persona} if persona else None
            resp = await self._send(session, "POST", self.token_url, params=params)
            async with resp:
                if resp.status >= 400:
                    raise EcommerceAiError(f"token endpoint returned {resp.status} for persona {persona!r}")
                body = await resp.json(content_type=None)
            token = body.get("accessToken") if isinstance(body, dict) else None
            if not token:
                raise EcommerceAiError("token endpoint response has no accessToken")
            return token
        if self._token:
            return self._token
        raise EcommerceAiError("set ECOMMERCE_AI_TOKEN_URL or ECOMMERCE_AI_TOKEN")

    # ── HTTP ──────────────────────────────────────────────────────────────────

    async def _send(self, session, method, url, **kwargs) -> aiohttp.ClientResponse:
        """One retry on connection errors only (request never reached the server)."""
        if not url.startswith("http"):
            url = self.base_url + url
        last = None
        for _ in range(2):
            try:
                return await session.request(method, url, **kwargs)
            except (aiohttp.ClientConnectorError, aiohttp.ConnectionTimeoutError) as e:
                last = e   # never connected: safe to retry
            except TimeoutError as e:   # asyncio.TimeoutError is an alias on 3.11+
                raise EcommerceAiError(f"ecommerce-ai timed out ({method} {_path(url)})") from e
        raise EcommerceAiError(
            f"ecommerce-ai is not reachable at {self.base_url} — is the service running? "
            f"({getattr(last, 'os_error', None) or type(last).__name__})"
        ) from last

    async def _request_json(self, session, method, path, headers, body, expect) -> dict:
        resp = await self._send(session, method, path, headers=headers, json=body)
        async with resp:
            if resp.status != expect:
                raise EcommerceAiError(await _describe_error(resp, path))
            return await resp.json(content_type=None)

    async def _stream(self, session, path, headers, body, state) -> None:
        resp = await self._send(session, "POST", path, headers=headers, json=body)
        async with resp:
            if resp.status != 200:
                raise EcommerceAiError(await _describe_error(resp, path))
            text = ""
            try:
                async for event, data in _iter_sse(resp):
                    if event == "token":
                        text += data.get("text", "")
                    elif event == "message.replaced":
                        text = data.get("text", "")
                    elif event == "tool.call":
                        args = data.get("arguments")
                        state["traces"].append({
                            "type":  "tool_call",
                            "agent": data.get("name"),
                            "name":  data.get("name"),
                            "args":  sorted(args) if isinstance(args, dict) else [],
                        })
                    elif event == "approval.required":
                        state["pending_approval"] = data
                        state["traces"].append({
                            "type": "approval_required", "action": data.get("action"),
                        })
                    elif event == "approval.resolved":
                        state["traces"].append({
                            "type": "approval_resolved", "decision": data.get("decision"),
                            "outcome": data.get("outcome"),
                        })
                    elif event == "message.end":
                        state["final_answer"]  = text
                        state["finish_reason"] = data.get("finishReason")
                        state["violations"]    = data.get("violations") or []
                    elif event == "error":
                        state["error"] = {"code": data.get("code"), "message": data.get("message")}
                        state["traces"].append({
                            "type": "error", "code": data.get("code"), "message": data.get("message"),
                        })
            except TimeoutError as e:
                raise EcommerceAiError(f"ecommerce-ai stream timed out ({path})") from e


# ── helpers ───────────────────────────────────────────────────────────────────

async def _iter_sse(resp: aiohttp.ClientResponse):
    """Yield (event, data_dict) from a text/event-stream response."""
    event, data_lines = None, []
    async for raw in resp.content:
        line = raw.decode("utf-8").rstrip("\r\n")
        if not line:
            if event and data_lines:
                try:
                    data = json.loads("\n".join(data_lines))
                except json.JSONDecodeError:
                    data = {}
                yield event, data if isinstance(data, dict) else {}
            event, data_lines = None, []
        elif line.startswith(":"):
            continue   # keep-alive comment
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        # "id:" and unknown fields are ignored


async def _describe_error(resp: aiohttp.ClientResponse, path: str) -> str:
    try:
        body = await resp.json(content_type=None)
        detail = body.get("code") or body.get("detail") if isinstance(body, dict) else None
        msg = body.get("message", "") if isinstance(body, dict) else ""
    except Exception:
        detail, msg = None, ""
    return f"ecommerce-ai returned {resp.status} for {_path(path)}: {detail or 'error'} {msg}".strip()


def _path(url: str) -> str:
    """Strip scheme/host and query so URLs with params never leak into messages."""
    from urllib.parse import urlsplit
    return urlsplit(url).path or url
