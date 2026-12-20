"""Connector framework.

A connector exposes one or more read-only tools to the research agent. Each tool
has a live implementation (real API) and a demo implementation (fixtures in
data/demo/<connector>.json), chosen per connector:

  credentials set               -> live
  no credentials, demo mode     -> demo fixtures
  no credentials, live mode     -> connector is switched off
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

from ..config import Settings

MAX_RESULT_CHARS = 12000


@dataclass
class Tool:
    name: str
    description: str
    properties: dict[str, dict]
    live: Callable[[dict], Any]
    demo: Callable[[dict], Any]
    required: list[str] = field(default_factory=list)

    def spec(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": self.properties,
                "required": self.required or list(self.properties),
                "additionalProperties": False,
            },
        }


def env(name: str) -> str | None:
    value = os.getenv(name)
    return value if value else None


class Connector:
    name: str = "base"
    description: str = ""
    required_env: tuple[str, ...] = ()

    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        self.settings = settings
        self.http = http or httpx.Client(timeout=20.0)
        self._demo_cache: dict | None = None

    # ------------------------------------------------------------------ mode
    def has_credentials(self) -> bool:
        return all(env(v) for v in self.required_env)

    @property
    def mode(self) -> str:
        if self.has_credentials():
            return "live"
        return "demo" if self.settings.connector_mode == "demo" else "off"

    # ------------------------------------------------------------------ tools
    def tools(self) -> list[Tool]:
        raise NotImplementedError

    def run(self, tool: Tool, args: dict) -> Any:
        return tool.live(args) if self.mode == "live" else tool.demo(args)

    # ------------------------------------------------------------------ demo helpers
    @property
    def demo_data(self) -> dict:
        if self._demo_cache is None:
            path: Path = self.settings.demo_dir / f"{self.name}.json"
            self._demo_cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return self._demo_cache

    @staticmethod
    def match(value: Any, needle: str) -> bool:
        return needle.strip().lower() in str(value).lower() if needle else False

    # ------------------------------------------------------------------ http helper
    def get_json(self, url: str, **kwargs: Any) -> Any:
        resp = self.http.get(url, **kwargs)
        resp.raise_for_status()
        return resp.json()

    def post_json(self, url: str, **kwargs: Any) -> Any:
        resp = self.http.post(url, **kwargs)
        resp.raise_for_status()
        return resp.json()


def render_result(value: Any) -> str:
    """Tool results go back to Claude as JSON text, capped so one tool cannot flood the context."""
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + f'... [truncated, {len(text)} chars total; narrow the query]'
    return text
