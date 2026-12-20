"""Config-driven REST connectors, for systems without a dedicated class (e.g. Spiffy).

Each entry in config/http_connectors.json becomes a connector; each of its
endpoints becomes a read-only GET tool. Adding a system for a later phase is a
config change, not a code change.

{
  "name": "spiffy",
  "description": "...",
  "base_url_env": "SPIFFY_API_URL",
  "auth": {"type": "bearer", "token_env": "SPIFFY_API_TOKEN"},
  "tools": [
    {"name": "spiffy_find_orders", "description": "...", "path": "/orders",
     "query": {"email": "Customer email"}}
  ]
}

auth.type: bearer (token_env) | header (header, token_env) | basic (user_env, password_env) | none
Path placeholders like /orders/{order_id} are filled from the tool arguments.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from ..config import BASE_DIR, Settings
from .base import Connector, Tool, env

CONFIG_FILE = BASE_DIR / "config" / "http_connectors.json"


class GenericRestConnector(Connector):
    def __init__(self, settings: Settings, spec: dict, http: httpx.Client | None = None) -> None:
        super().__init__(settings, http)
        self.spec = spec
        self.name = spec["name"]
        self.description = spec.get("description", "")
        auth = spec.get("auth", {"type": "none"})
        self.required_env = tuple(
            [spec["base_url_env"]] + [auth[k] for k in ("token_env", "user_env", "password_env") if k in auth]
        )

    def _request_kwargs(self) -> dict:
        auth = self.spec.get("auth", {"type": "none"})
        kind = auth.get("type", "none")
        if kind == "bearer":
            return {"headers": {"Authorization": f"Bearer {env(auth['token_env'])}"}}
        if kind == "header":
            return {"headers": {auth["header"]: env(auth["token_env"])}}
        if kind == "basic":
            return {"auth": (env(auth["user_env"]), env(auth["password_env"]))}
        return {}

    def tools(self) -> list[Tool]:
        out = []
        for t in self.spec.get("tools", []):
            path_params = re.findall(r"{(\w+)}", t["path"])
            params = {p: {"type": "string", "description": p} for p in path_params}
            params.update({q: {"type": "string", "description": d} for q, d in t.get("query", {}).items()})
            out.append(Tool(
                name=t["name"], description=t["description"], properties=params,
                live=lambda args, t=t: self._live(t, args),
                demo=lambda args, t=t: self._demo(t, args),
            ))
        return out

    def _live(self, tool: dict, args: dict) -> Any:
        base = env(self.spec["base_url_env"]).rstrip("/")
        path = tool["path"]
        for key in re.findall(r"{(\w+)}", path):
            path = path.replace("{" + key + "}", quote(str(args.get(key, "")), safe=""))
        query = {q: args[q] for q in tool.get("query", {}) if args.get(q)}
        return self.get_json(base + path, params=query, **self._request_kwargs())

    def _demo(self, tool: dict, args: dict) -> Any:
        rows = self.demo_data.get(tool["name"], [])
        needles = [v for v in args.values() if v]
        return [r for r in rows if any(self.match(json.dumps(r), n) for n in needles)]


def load_generic_connectors(settings: Settings, path: Path = CONFIG_FILE) -> list[GenericRestConnector]:
    if not path.exists():
        return []
    specs = json.loads(path.read_text(encoding="utf-8"))
    return [GenericRestConnector(settings, s) for s in specs]
