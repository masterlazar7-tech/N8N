from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest

# Keep tests offline and independent of any local .env
for var in ["WOOCOMMERCE_URL", "HUBSPOT_TOKEN", "GHL_TOKEN", "STRIPE_API_KEY", "PAYPAL_CLIENT_ID",
            "SPIFFY_API_URL", "FACTS_DB_URL", "MEMORY_DB_URL", "SERVICE_API_KEY"]:
    os.environ.pop(var, None)
os.environ["CONNECTOR_MODE"] = "demo"

from app.config import Settings  # noqa: E402
from app.connectors import ConnectorRegistry  # noqa: E402
from app.knowledge import KnowledgeBase  # noqa: E402
from app.memory import MemoryStore  # noqa: E402
from app.models import (  # noqa: E402
    Draft,
    Fact,
    LearnedRule,
    LearningResult,
    ResearchReport,
    Review,
    ReviewIssue,
    Triage,
)
from app.orchestrator import Pipeline  # noqa: E402


def make_triage(**overrides) -> Triage:
    base = dict(
        intent="order_status", secondary_intents=[], summary="Customer asks where order 10452 is.",
        sentiment="frustrated", urgency="normal", language="en", customer_email="jane.doe@example.com",
        customer_name="Jane", order_ids=["10452"], transaction_ids=[], other_identifiers=[],
        systems_to_check=["woocommerce", "stripe"], escalate=False, escalation_reason="", no_reply_needed=False,
    )
    base.update(overrides)
    return Triage(**base)


class FakeLLM:
    """Scripted stand-in for Claude. Research really calls the connector tools."""

    def __init__(self) -> None:
        self.triage = make_triage()
        self.reviews = [
            Review(verdict="revise", issues=[ReviewIssue(kind="tone", detail="Sign-off missing")],
                   confidence=0.6, notes_for_writer="Add the team sign-off."),
            Review(verdict="approve", issues=[], confidence=0.93, notes_for_writer=""),
        ]
        self.learning = LearningResult(
            new_rules=[LearnedRule(text="Always mention the restock date for backordered items.", scope="order_status")],
            retire_rule_ids=[], summary="Mention restock dates.",
        )
        self.calls: list[tuple[str, str]] = []
        self.tool_outputs: dict[str, str] = {}

    def structured(self, *, agent, system, user, output, effort):
        self.calls.append((agent, user))
        if output is Triage:
            return self.triage
        if output is Draft:
            revised = "previous_draft" in user
            return Draft(subject="Re: Order 10452",
                         body="Hi Jane,\n\nYour tent is on backorder until Dec 28.\n\n"
                              + ("Happy trails,\nThe Northwind Team" if revised else ""),
                         facts_used=["Order 10452 is processing"], assumptions=[], human_actions=[])
        if output is Review:
            return self.reviews.pop(0) if len(self.reviews) > 1 else self.reviews[0]
        if output is LearningResult:
            return self.learning
        raise AssertionError(output)

    def tool_loop(self, *, agent, system, user, output, effort, tools, execute, max_turns):
        self.calls.append((agent, user))
        names = {t["name"] for t in tools}
        for name, args in [("woocommerce_get_order", {"order_id": "10452"}),
                           ("facts_db_query", {"sql": "SELECT title, eta FROM known_issues WHERE status='open'"})]:
            assert name in names
            self.tool_outputs[name] = execute(name, args)
        return ResearchReport(
            facts=[Fact(fact="Order 10452 status processing", source="woocommerce_get_order"),
                   Fact(fact="TrailLite backorder ETA 2026-12-28", source="facts_db_query")],
            customer_profile="Long-time customer", open_questions=[], human_actions=[])


ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def settings(tmp_path) -> Settings:
    return replace(Settings(), data_dir=ROOT / "data", memory_db_url=f"sqlite:///{(tmp_path / 'm.db').as_posix()}",
                   connector_mode="demo", auto_send_enabled=False)


@pytest.fixture
def kb(settings) -> KnowledgeBase:
    return KnowledgeBase(settings.knowledge_dir, settings.brand_voice_dir)


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def pipeline(settings, kb, fake_llm) -> Pipeline:
    return Pipeline(settings, fake_llm, kb, MemoryStore(settings.resolved_memory_db_url),
                    ConnectorRegistry(settings, kb))
