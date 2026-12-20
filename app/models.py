"""Data shapes shared by the API, the agents and the memory store.

The agent output models double as JSON schemas for Claude's structured outputs,
so keep them to types structured outputs supports (no numeric min/max, etc.).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Intent = Literal[
    "order_status",
    "shipping_issue",
    "return_or_refund",
    "billing_or_payment",
    "subscription_change",
    "product_question",
    "technical_support",
    "account_access",
    "complaint",
    "partnership_or_sales",
    "general_question",
    "spam_or_automated",
    "other",
]


# --------------------------------------------------------------------------- API input
class Attachment(BaseModel):
    filename: str
    content_type: str | None = None
    text: str | None = Field(None, description="Extracted text, if any")


class EmailIn(BaseModel):
    message_id: str | None = Field(None, description="Mailbox Message-ID, used to de-duplicate")
    thread_id: str | None = None
    from_email: str
    from_name: str | None = None
    to_email: str | None = None
    subject: str = ""
    body: str
    received_at: str | None = None
    thread_history: list[str] = Field(default_factory=list, description="Earlier messages, oldest first")
    attachments: list[Attachment] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)


# --------------------------------------------------------------------------- agent outputs
class Triage(BaseModel):
    intent: Intent
    secondary_intents: list[Intent]
    summary: str = Field(description="One or two sentences: what the customer wants")
    sentiment: Literal["positive", "neutral", "frustrated", "angry"]
    urgency: Literal["low", "normal", "high", "critical"]
    language: str = Field(description="ISO 639-1 code of the customer's language")
    customer_email: str
    customer_name: str
    order_ids: list[str]
    transaction_ids: list[str]
    other_identifiers: list[str]
    systems_to_check: list[str] = Field(description="Names of connected systems worth querying")
    escalate: bool = Field(description="True if a human must handle this regardless of the draft")
    escalation_reason: str
    no_reply_needed: bool = Field(description="True for spam, auto-replies, newsletters, bounces")


class Fact(BaseModel):
    fact: str
    source: str = Field(description="Tool or document the fact came from")


class ResearchReport(BaseModel):
    facts: list[Fact]
    customer_profile: str = Field(description="Short profile across systems, or empty")
    open_questions: list[str] = Field(description="What could not be confirmed")
    human_actions: list[str] = Field(description="Actions a human must take, e.g. issue a refund")


class Draft(BaseModel):
    subject: str
    body: str
    facts_used: list[str]
    assumptions: list[str]
    human_actions: list[str] = Field(description="Promises in the email that a human must carry out")


class ReviewIssue(BaseModel):
    kind: Literal["unsupported_claim", "policy_violation", "tone", "missing_answer", "privacy", "other"]
    detail: str


class Review(BaseModel):
    verdict: Literal["approve", "revise", "escalate"]
    issues: list[ReviewIssue]
    confidence: float = Field(description="0.0 to 1.0: how safe it is to send this draft unedited")
    notes_for_writer: str


class LearnedRule(BaseModel):
    text: str = Field(description="A reusable instruction, phrased as a rule for future replies")
    scope: str = Field(description="'global' or one intent name")


class LearningResult(BaseModel):
    new_rules: list[LearnedRule]
    retire_rule_ids: list[int] = Field(description="Existing rule ids the correction contradicts")
    summary: str


# --------------------------------------------------------------------------- API output
class Decision(BaseModel):
    action: Literal["auto_send", "human_review", "escalate", "ignore"]
    reasons: list[str]


class ProcessResult(BaseModel):
    run_id: str
    status: Literal["completed", "failed", "duplicate"]
    triage: Triage | None = None
    research: ResearchReport | None = None
    draft: Draft | None = None
    review: Review | None = None
    decision: Decision | None = None
    revisions: int = 0
    trace: list[dict] = Field(default_factory=list)
    error: str | None = None


class FeedbackIn(BaseModel):
    run_id: str
    action: Literal["approve", "correct", "reject"]
    final_reply: str | None = Field(None, description="The reply as actually sent (for 'correct')")
    comment: str | None = Field(None, description="Why it was changed, in the reviewer's words")
    reviewer: str | None = None
    send: bool = Field(False, description="Also send the reply to the customer through the n8n send webhook")


class InstructionIn(BaseModel):
    text: str = Field(description="A free-form instruction, e.g. 'Never promise delivery dates'")
    reviewer: str | None = None
