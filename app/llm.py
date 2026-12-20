"""Thin wrapper around the Claude Messages API used by every agent.

Two call shapes cover all agents:
  * structured()  - one request, JSON output validated against a Pydantic model
  * tool_loop()   - Claude calls our (read-only) tools until it can answer, then
                    returns JSON validated against a Pydantic model

Anything that implements the same two methods can stand in for Claude
(the tests use a scripted fake).
"""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Protocol, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

from .config import Settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 16000


class AgentError(RuntimeError):
    """An agent could not produce a usable answer."""


class LLM(Protocol):
    def structured(
        self, *, agent: str, system: list[str], user: str, output: type[T], effort: str
    ) -> T: ...

    def tool_loop(
        self,
        *,
        agent: str,
        system: list[str],
        user: str,
        output: type[T],
        effort: str,
        tools: list[dict],
        execute: Callable[[str, dict], str],
        max_turns: int,
    ) -> T: ...


class Usage:
    """Running token totals for one pipeline run, per agent."""

    def __init__(self) -> None:
        self.by_agent: dict[str, dict[str, int]] = {}

    def add(self, agent: str, usage: Any) -> None:
        row = self.by_agent.setdefault(
            agent, {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "calls": 0}
        )
        row["calls"] += 1
        row["input"] += getattr(usage, "input_tokens", 0) or 0
        row["output"] += getattr(usage, "output_tokens", 0) or 0
        row["cache_read"] += getattr(usage, "cache_read_input_tokens", 0) or 0
        row["cache_write"] += getattr(usage, "cache_creation_input_tokens", 0) or 0


# Token usage of the pipeline run on the current thread (set by the orchestrator).
current_usage: ContextVar[Usage | None] = ContextVar("current_usage", default=None)


def _system_blocks(parts: list[str]) -> list[dict]:
    """Stable parts first; the cache breakpoint goes on the last one."""
    blocks = [{"type": "text", "text": p} for p in parts if p]
    if blocks:
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
    return blocks


class ClaudeLLM:
    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None) -> None:
        self.settings = settings
        self.client = client or anthropic.Anthropic()
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool")

    # ------------------------------------------------------------------ internals
    def _create(self, agent: str, **kwargs: Any):
        extra: dict[str, Any] = {}
        if self.settings.refusal_fallback:
            # On a safety decline the API re-runs the request on a fallback model.
            extra = {"betas": [FALLBACK_BETA], "fallbacks": "default"}
        response = self.client.beta.messages.create(
            model=self.settings.model, max_tokens=MAX_TOKENS, **extra, **kwargs
        )
        if (usage := current_usage.get()) is not None:
            usage.add(agent, response.usage)
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            raise AgentError(
                f"{agent}: request declined ({getattr(details, 'category', None)}): "
                f"{getattr(details, 'explanation', '')}"
            )
        if response.stop_reason == "max_tokens":
            raise AgentError(f"{agent}: output hit max_tokens")
        return response

    @staticmethod
    def _output_config(output: type[BaseModel], effort: str) -> dict:
        return {
            "effort": effort,
            "format": {"type": "json_schema", "schema": anthropic.transform_schema(output)},
        }

    @staticmethod
    def _parse(agent: str, response: Any, output: type[T]) -> T:
        text = "".join(b.text for b in response.content if b.type == "text")
        try:
            return output.model_validate_json(text)
        except ValidationError as exc:
            raise AgentError(f"{agent}: output did not match schema: {exc}") from exc

    # ------------------------------------------------------------------ public
    def structured(
        self, *, agent: str, system: list[str], user: str, output: type[T], effort: str
    ) -> T:
        response = self._create(
            agent,
            system=_system_blocks(system),
            messages=[{"role": "user", "content": user}],
            output_config=self._output_config(output, effort),
        )
        return self._parse(agent, response, output)

    def tool_loop(
        self,
        *,
        agent: str,
        system: list[str],
        user: str,
        output: type[T],
        effort: str,
        tools: list[dict],
        execute: Callable[[str, dict], str],
        max_turns: int,
    ) -> T:
        if not tools:
            return self.structured(agent=agent, system=system, user=user, output=output, effort=effort)

        messages: list[dict] = [{"role": "user", "content": user}]
        common = {
            "system": _system_blocks(system),
            "tools": tools,
            "output_config": self._output_config(output, effort),
        }
        for _ in range(max_turns):
            response = self._create(agent, messages=messages, **common)
            # Append the whole content unchanged (thinking blocks included).
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "pause_turn":
                continue
            calls = [b for b in response.content if b.type == "tool_use"]
            if not calls:
                return self._parse(agent, response, output)
            # Run this turn's calls in parallel; return every result in one message.
            results = list(self._pool.map(lambda c: self._run_tool(execute, c), calls))
            messages.append({"role": "user", "content": results})

        # Turn budget spent: ask for the answer with what has been gathered.
        messages.append(
            {"role": "user", "content": "Tool budget reached. Give your final answer now from what you have."}
        )
        response = self._create(agent, messages=messages, tool_choice={"type": "none"}, **common)
        return self._parse(agent, response, output)

    @staticmethod
    def _run_tool(execute: Callable[[str, dict], str], call: Any) -> dict:
        try:
            content = execute(call.name, dict(call.input))
            return {"type": "tool_result", "tool_use_id": call.id, "content": content}
        except Exception as exc:  # report the failure to Claude instead of crashing the run
            log.warning("tool %s failed: %s", call.name, exc)
            return {
                "type": "tool_result",
                "tool_use_id": call.id,
                "content": f"Error: {exc}",
                "is_error": True,
            }


def to_json(value: Any) -> str:
    """Compact, stable JSON for tool results and prompts."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
