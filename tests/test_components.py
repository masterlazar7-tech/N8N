from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.connectors import ConnectorRegistry
from app.connectors.facts_db import check_select
from app.llm import AgentError, ClaudeLLM, Usage, current_usage
from app.models import ResearchReport, Triage

from .conftest import make_triage


# ---------------------------------------------------------------- connectors
def test_demo_connectors_answer(settings, kb):
    reg = ConnectorRegistry(settings, kb)
    orders = json.loads(reg.execute("woocommerce_find_orders", {"email": "mark.lee@example.com"}))
    assert orders[0]["number"] == "10388"
    billing = json.loads(reg.execute("stripe_customer_billing", {"email": "anna.k@example.com"}))
    assert billing["subscriptions"][0]["status"] == "active"
    assert json.loads(reg.execute("paypal_get_transaction", {"transaction_id": "7XK12345AB678901C"}))["transaction"]
    assert json.loads(reg.execute("spiffy_find_orders", {"email": "anna.k@example.com"}))[0]["order_id"] == "SPF-5521"
    assert "knowledge_search" in {t["name"] for t in reg.tool_specs()}
    hits = json.loads(reg.execute("knowledge_search", {"query": "dishwasher bottle lid"}))
    assert "Summit" in hits[0]["source"]


def test_tool_specs_are_strict_and_sorted(settings, kb):
    specs = ConnectorRegistry(settings, kb).tool_specs()
    names = [s["name"] for s in specs]
    assert names == sorted(names)
    for s in specs:
        assert s["strict"] is True and s["input_schema"]["additionalProperties"] is False


def test_live_mode_switches_off_unconfigured(settings, kb):
    reg = ConnectorRegistry(replace(settings, connector_mode="live"), kb)
    names = {s["name"] for s in reg.tool_specs()}
    assert names == {"knowledge_search"}


@pytest.mark.parametrize("sql", [
    "DELETE FROM known_issues", "SELECT 1; DROP TABLE x", "UPDATE t SET a=1",
    "WITH x AS (SELECT 1) DELETE FROM t", "PRAGMA table_info(t)",
])
def test_sql_guard_blocks_writes(sql):
    with pytest.raises(ValueError):
        check_select(sql)


def test_sql_guard_allows_select():
    assert check_select("SELECT * FROM known_issues;") == "SELECT * FROM known_issues"


def test_facts_db_is_read_only(settings, kb):
    reg = ConnectorRegistry(settings, kb)
    schema = json.loads(reg.execute("facts_db_schema", {}))
    assert "known_issues" in schema


# ---------------------------------------------------------------- knowledge
def test_kb_loads_rules_voice_and_sections(kb):
    stats = kb.stats()
    assert stats["has_rules"] and stats["voice_samples"] == 3 and stats["sections"] >= 6
    assert kb.search("return refund 30 days")[0].title == "Returns and refunds"


# ---------------------------------------------------------------- Claude wrapper (fake HTTP client)
def _msg(content, stop="end_turn"):
    return SimpleNamespace(content=content, stop_reason=stop, stop_details=None,
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5,
                                                 cache_read_input_tokens=3, cache_creation_input_tokens=0))


def _text(s):
    return SimpleNamespace(type="text", text=s)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        return self.responses.pop(0)


def test_structured_request_shape(settings):
    triage = make_triage()
    client = FakeClient([_msg([_text(triage.model_dump_json())])])
    llm = ClaudeLLM(settings, client=client)
    usage = Usage()
    token = current_usage.set(usage)
    try:
        out = llm.structured(agent="triage", system=["role", "rules"], user="email", output=Triage, effort="low")
    finally:
        current_usage.reset(token)
    assert out == triage
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["fallbacks"] == "default" and req["betas"] == ["server-side-fallback-2026-07-01"]
    assert req["output_config"]["effort"] == "low"
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in req
    assert usage.by_agent["triage"]["calls"] == 1


def test_tool_loop_runs_tools_and_returns_errors(settings):
    report = ResearchReport(facts=[], customer_profile="", open_questions=[], human_actions=[])
    calls = [SimpleNamespace(type="tool_use", id="t1", name="ok_tool", input={"q": "a"}),
             SimpleNamespace(type="tool_use", id="t2", name="bad_tool", input={})]
    client = FakeClient([_msg(calls, stop="tool_use"), _msg([_text(report.model_dump_json())])])
    llm = ClaudeLLM(settings, client=client)

    def execute(name, args):
        if name == "bad_tool":
            raise RuntimeError("boom")
        return "result"

    out = llm.tool_loop(agent="research", system=["r"], user="u", output=ResearchReport, effort="medium",
                        tools=[{"name": "ok_tool"}], execute=execute, max_turns=4)
    assert out == report
    msgs = client.requests[1]["messages"]  # same list object; the final assistant turn was appended after
    results = next(m["content"] for m in msgs if m["role"] == "user" and isinstance(m["content"], list))
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert results[1]["is_error"] is True and "boom" in results[1]["content"]


def test_refusal_raises(settings):
    client = FakeClient([_msg([], stop="refusal")])
    with pytest.raises(AgentError):
        ClaudeLLM(settings, client=client).structured(agent="x", system=["s"], user="u", output=Triage,
                                                     effort="low")


def test_fallback_can_be_disabled(settings):
    client = FakeClient([_msg([_text(make_triage().model_dump_json())])])
    ClaudeLLM(replace(settings, refusal_fallback=False), client=client).structured(
        agent="t", system=["s"], user="u", output=Triage, effort="low")
    assert "fallbacks" not in client.requests[0] and "betas" not in client.requests[0]
