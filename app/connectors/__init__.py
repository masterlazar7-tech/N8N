"""Connector registry: builds every connector and exposes the active tools."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from ..config import Settings
from ..knowledge import KnowledgeBase
from .base import Connector, Tool, render_result
from .facts_db import FactsDbConnector
from .gohighlevel import GoHighLevelConnector
from .http_generic import load_generic_connectors
from .hubspot import HubSpotConnector
from .paypal import PayPalConnector
from .stripe import StripeConnector
from .woocommerce import WooCommerceConnector

log = logging.getLogger(__name__)

BUILTIN = [WooCommerceConnector, HubSpotConnector, GoHighLevelConnector, StripeConnector, PayPalConnector,
           FactsDbConnector]


class KnowledgeConnector(Connector):
    """Lets the research agent search the knowledge base on its own."""

    name = "knowledge"
    description = "Company knowledge base: products, policies, how-tos"

    def __init__(self, settings: Settings, kb: KnowledgeBase) -> None:
        super().__init__(settings, http=None)
        self.kb = kb

    @property
    def mode(self) -> str:
        return "live"

    def tools(self) -> list[Tool]:
        def search(args: dict) -> Any:
            return [{"source": f"{s.source} > {s.title}", "text": s.text} for s in self.kb.search(args["query"], 4)]

        return [Tool(name="knowledge_search",
                     description="Search the company knowledge base (products, policies, procedures).",
                     properties={"query": {"type": "string"}}, live=search, demo=search)]


class ConnectorRegistry:
    def __init__(self, settings: Settings, kb: KnowledgeBase, http: httpx.Client | None = None) -> None:
        self.settings = settings
        http = http or httpx.Client(timeout=20.0)
        connectors: list[Connector] = [cls(settings, http) for cls in BUILTIN]
        connectors += load_generic_connectors(settings)
        connectors.append(KnowledgeConnector(settings, kb))
        self.connectors = {c.name: c for c in connectors}
        self._tools: dict[str, tuple[Connector, Tool]] = {}
        for c in self.active():
            for t in c.tools():
                self._tools[t.name] = (c, t)

    def active(self) -> list[Connector]:
        return [c for c in self.connectors.values() if c.mode != "off"]

    def status(self) -> dict[str, dict]:
        return {n: {"mode": c.mode, "description": c.description} for n, c in self.connectors.items()}

    def tool_specs(self, systems: list[str] | None = None) -> list[dict]:
        """Tool definitions, sorted by name so the prompt prefix stays cacheable.

        If `systems` is given, only those connectors (plus knowledge and facts_db) are offered.
        """
        keep = None if systems is None else set(systems) | {"knowledge", "facts_db"}
        return [t.spec() for name, (c, t) in sorted(self._tools.items())
                if keep is None or c.name in keep]

    def execute(self, tool_name: str, args: dict) -> str:
        if tool_name not in self._tools:
            raise ValueError(f"Unknown tool {tool_name}")
        connector, tool = self._tools[tool_name]
        log.info("tool %s (%s) %s", tool_name, connector.mode, list(args))
        return render_result(connector.run(tool, args))
