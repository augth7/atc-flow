"""One place to configure the language model for every agent.

Set in .env (see .env.example), for any OpenAI-compatible Qwen endpoint:
    ATC_MODEL=openai/qwen2.5-72b-instruct
    ATC_BASE_URL=https://<provider>/v1
    ATC_API_KEY=<token>
"""

from __future__ import annotations

import json
import os
from functools import lru_cache

import httpx
from crewai import LLM
from crewai.llms.hooks.base import BaseInterceptor


class DropStrictSchemas(BaseInterceptor[httpx.Request, httpx.Response]):
    """Remove `"strict": true` from tool and response-format schemas.

    CrewAI marks every tool strict. The course's vLLM endpoint then compiles a
    grammar for it, and for a tool without arguments (detect_conflicts,
    check_consistency, ...) that request never returns. Without the flag the
    same call answers in ~1 s; the tools still validate their own inputs.
    """

    def on_outbound(self, message: httpx.Request) -> httpx.Request:
        if not message.url.path.endswith("/chat/completions"):
            return message
        body = json.loads(message.content or b"{}")
        changed = False
        for tool in body.get("tools") or []:
            changed |= tool.get("function", {}).pop("strict", None) is not None
        schema = (body.get("response_format") or {}).get("json_schema")
        if isinstance(schema, dict):
            changed |= schema.pop("strict", None) is not None
        if not changed:
            return message
        headers = {k: v for k, v in message.headers.items() if k.lower() != "content-length"}
        return httpx.Request(message.method, message.url, headers=headers, content=json.dumps(body).encode())

    def on_inbound(self, message: httpx.Response) -> httpx.Response:
        return message

    async def aon_outbound(self, message: httpx.Request) -> httpx.Request:
        return self.on_outbound(message)

    async def aon_inbound(self, message: httpx.Response) -> httpx.Response:
        return message


@lru_cache(maxsize=1)
def get_llm() -> LLM:
    model = os.environ.get("ATC_MODEL")
    if not model:
        raise RuntimeError(
            "ATC_MODEL is not set. Copy .env.example to .env and fill it in, "
            "or run with --offline to use the deterministic pipeline."
        )
    return LLM(
        model=model,
        base_url=os.environ.get("ATC_BASE_URL") or None,
        api_key=os.environ.get("ATC_API_KEY") or None,
        temperature=float(os.environ.get("ATC_TEMPERATURE", "0.2")),
        timeout=float(os.environ.get("ATC_TIMEOUT", "180")),
        max_retries=int(os.environ.get("ATC_MAX_RETRIES", "3")),
        interceptor=DropStrictSchemas(),
    )
