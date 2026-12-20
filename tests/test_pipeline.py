from __future__ import annotations

from dataclasses import replace

import pytest

from app.models import EmailIn, FeedbackIn, InstructionIn

from .conftest import make_triage

EMAIL = EmailIn(message_id="<abc@mail>", from_email="jane.doe@example.com", from_name="Jane Doe",
                subject="Where is my tent??", body="I ordered a tent (order #10452) 9 days ago. Where is it?")


def test_full_run_revises_then_waits_for_human(pipeline, fake_llm):
    result = pipeline.process(EMAIL)
    assert result.status == "completed", result.error
    assert result.revisions == 1
    assert result.review.verdict == "approve"
    assert "The Northwind Team" in result.draft.body
    # auto-send is off by default, so a person reviews it
    assert result.decision.action == "human_review"
    assert "Auto-send is off" in result.decision.reasons
    # research really hit the demo connectors
    assert "backorder" in fake_llm.tool_outputs["woocommerce_get_order"].lower()
    assert "2026-12-28" in fake_llm.tool_outputs["facts_db_query"]
    # writer saw the company rules, brand voice and knowledge
    writer_prompt = next(u for a, u in fake_llm.calls if a == "writer")
    assert "<facts>" in writer_prompt and "<knowledge>" in writer_prompt
    steps = [t["step"] for t in result.trace]
    assert steps[:2] == ["triage", "research"] and "writer_revision" in steps


def test_auto_send_when_enabled_and_confident(pipeline):
    pipeline.settings = replace(pipeline.settings, auto_send_enabled=True)
    assert pipeline.process(EMAIL).decision.action == "auto_send"


def test_escalation_beats_auto_send(pipeline, fake_llm):
    pipeline.settings = replace(pipeline.settings, auto_send_enabled=True)
    fake_llm.triage = make_triage(escalate=True, escalation_reason="Chargeback threat")
    decision = pipeline.process(EMAIL).decision
    assert decision.action == "escalate" and decision.reasons == ["Chargeback threat"]


def test_spam_is_ignored_without_research(pipeline, fake_llm):
    fake_llm.triage = make_triage(no_reply_needed=True, intent="spam_or_automated")
    result = pipeline.process(EMAIL)
    assert result.decision.action == "ignore"
    assert [a for a, _ in fake_llm.calls] == ["triage"]


def test_duplicate_message_id_is_not_reprocessed(pipeline, fake_llm):
    first = pipeline.process(EMAIL)
    n = len(fake_llm.calls)
    again = pipeline.process(EMAIL)
    assert again.status == "duplicate" and again.run_id == first.run_id
    assert len(fake_llm.calls) == n


def test_agent_failure_becomes_human_review(pipeline, fake_llm):
    def boom(**_):
        raise RuntimeError("API down")
    fake_llm.tool_loop = boom
    result = pipeline.process(EMAIL)
    assert result.status == "failed" and result.decision.action == "human_review"
    assert pipeline.memory.get_run(result.run_id) is not None


def test_correction_feeds_memory_and_pending_rules(pipeline, fake_llm):
    run = pipeline.process(EMAIL)
    out = pipeline.feedback(FeedbackIn(run_id=run.run_id, action="correct",
                                       final_reply="Hi Jane, your tent restocks Dec 28...",
                                       comment="Always give the restock date"))
    assert out["exemplar_id"] and out["learning"]["rules_added"][0]["status"] == "pending"
    assert pipeline.memory.active_rules("order_status") == []  # waits for approval

    rule_id = out["learning"]["rules_added"][0]["id"]
    pipeline.memory.set_rule_status(rule_id, "active")
    assert [r["id"] for r in pipeline.memory.active_rules("order_status")] == [rule_id]

    # the next similar email gets the corrected reply as an example and the rule
    second = EmailIn(from_email="x@example.com", subject="Where is my tent", body="My tent order has not arrived")
    pipeline.process(second)
    writer_prompt = [u for a, u in fake_llm.calls if a == "writer"][-1]
    assert "your tent restocks Dec 28" in writer_prompt
    assert "Always mention the restock date" in writer_prompt


def test_approve_stores_exemplar_without_learning(pipeline):
    run = pipeline.process(EMAIL)
    out = pipeline.feedback(FeedbackIn(run_id=run.run_id, action="approve"))
    assert out["exemplar_id"] and out["learning"] is None
    assert pipeline.memory.get_run(run.run_id)["feedback"] == "approve"


def test_correct_requires_final_reply(pipeline):
    run = pipeline.process(EMAIL)
    with pytest.raises(ValueError):
        pipeline.feedback(FeedbackIn(run_id=run.run_id, action="correct"))


def test_instruction_rules_are_active_at_once(pipeline):
    out = pipeline.instruct(InstructionIn(text="Always mention restock dates"))
    assert out["rules_added"][0]["status"] == "active"


def test_send_requires_webhook(pipeline):
    run = pipeline.process(EMAIL)
    with pytest.raises(ValueError, match="SEND_WEBHOOK_URL"):
        pipeline.feedback(FeedbackIn(run_id=run.run_id, action="approve", send=True))
    assert pipeline.memory.get_run(run.run_id)["feedback"] is None  # nothing recorded


def test_send_posts_reply_to_webhook(pipeline, monkeypatch):
    import app.orchestrator as orch
    sent = {}

    class Resp:
        def raise_for_status(self):
            pass

    def fake_post(url, headers, timeout, json):
        sent.update(url=url, headers=headers, json=json)
        return Resp()

    monkeypatch.setattr(orch.httpx, "post", fake_post)
    pipeline.settings = replace(pipeline.settings, send_webhook_url="http://n8n/webhook/send",
                                send_webhook_secret="s3")
    run = pipeline.process(EMAIL)
    out = pipeline.feedback(FeedbackIn(run_id=run.run_id, action="correct", final_reply="Edited", send=True))
    assert out["sent"] is True
    assert sent["json"]["body"] == "Edited" and sent["json"]["to_email"] == "jane.doe@example.com"
    assert sent["json"]["in_reply_to"] == "<abc@mail>" and sent["headers"]["X-Webhook-Secret"] == "s3"
