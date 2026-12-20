"""Runs the agents in order for one email, and turns staff feedback into memory.

    triage -> research -> [extra steps] -> knowledge + memory recall -> writer <-> reviewer -> decision

Later phases plug in as extra steps (see Step) without touching this flow.
"""

from __future__ import annotations

import logging

import httpx
import time
import uuid
from typing import Callable, Protocol

from .agents import LearningAgent, ResearchAgent, ReviewerAgent, RunContext, TriageAgent, WriterAgent
from .config import Settings
from .connectors import ConnectorRegistry
from .knowledge import KnowledgeBase
from .llm import LLM, Usage, current_usage
from .memory import MemoryStore
from .models import Decision, EmailIn, FeedbackIn, InstructionIn, LearningResult, ProcessResult

log = logging.getLogger(__name__)


class Step(Protocol):
    """A later-phase agent. It reads the context and may add to ctx.extra or ctx.research."""

    name: str

    def run(self, ctx: RunContext) -> None: ...


class NotFound(LookupError):
    pass


class Pipeline:
    def __init__(self, settings: Settings, llm: LLM, kb: KnowledgeBase, memory: MemoryStore,
                 registry: ConnectorRegistry, extra_steps: list[Step] | None = None) -> None:
        self.settings = settings
        self.kb = kb
        self.memory = memory
        self.registry = registry
        self.triage = TriageAgent(settings, llm, kb)
        self.research = ResearchAgent(settings, llm, kb, registry)
        self.writer = WriterAgent(settings, llm, kb)
        self.reviewer = ReviewerAgent(settings, llm, kb)
        self.learning = LearningAgent(settings, llm, kb)
        self.extra_steps = extra_steps or []

    # ================================================================== process an email
    def process(self, email: EmailIn) -> ProcessResult:
        if email.message_id:
            previous = self.memory.find_run_by_message_id(email.message_id)
            if previous:
                prior = self.memory.get_run(previous["id"])["result"]
                prior["status"] = "duplicate"
                return ProcessResult.model_validate(prior)

        ctx = RunContext(run_id=uuid.uuid4().hex, email=email)
        trace: list[dict] = []
        usage = Usage()
        token = current_usage.set(usage)
        result = ProcessResult(run_id=ctx.run_id, status="completed")

        def step(name: str, fn: Callable):
            started = time.perf_counter()
            try:
                return fn()
            finally:
                trace.append({"step": name, "seconds": round(time.perf_counter() - started, 2)})

        try:
            ctx.triage = step("triage", lambda: self.triage.run(ctx, self.registry.status()))
            result.triage = ctx.triage

            if ctx.triage.no_reply_needed:
                result.decision = Decision(action="ignore", reasons=["No reply needed (spam/automated)"])
                return result

            ctx.research = step("research", lambda: self.research.run(ctx))
            result.research = ctx.research

            for extra in self.extra_steps:
                step(extra.name, lambda e=extra: e.run(ctx))

            query = f"{email.subject}\n{ctx.triage.summary}\n{email.body[:3000]}"
            ctx.knowledge = self.kb.search(query, k=5)
            ctx.exemplars = self.memory.similar_exemplars(query, ctx.triage.intent, k=3)
            ctx.learned_rules = self.memory.active_rules(ctx.triage.intent)

            ctx.draft = step("writer", lambda: self.writer.run(ctx))
            revisions = 0
            while True:
                ctx.review = step("reviewer", lambda: self.reviewer.run(ctx))
                if ctx.review.verdict != "revise" or revisions >= self.settings.max_revisions:
                    break
                feedback = ctx.review
                ctx.draft = step("writer_revision", lambda: self.writer.run(ctx, feedback=feedback))
                revisions += 1

            result.draft, result.review, result.revisions = ctx.draft, ctx.review, revisions
            result.decision = self.decide(ctx)
            return result
        except Exception as exc:  # one bad email must not take the service down
            log.exception("run %s failed", ctx.run_id)
            result.status = "failed"
            result.error = f"{type(exc).__name__}: {exc}"
            result.decision = Decision(action="human_review", reasons=["Pipeline error: " + result.error])
            return result
        finally:
            current_usage.reset(token)
            trace.append({"step": "usage", "tokens": usage.by_agent})
            result.trace = trace
            self.memory.save_run(ctx.run_id, email.model_dump(), result.model_dump())

    def decide(self, ctx: RunContext) -> Decision:
        t, r, s = ctx.triage, ctx.review, self.settings
        if t.escalate:
            return Decision(action="escalate", reasons=[t.escalation_reason or "Triage escalated"])
        if r.verdict == "escalate":
            return Decision(action="escalate", reasons=[r.notes_for_writer or "Reviewer escalated"])

        blockers = []
        if not s.auto_send_enabled:
            blockers.append("Auto-send is off")
        if r.verdict != "approve":
            blockers.append("Reviewer did not approve after revisions")
        if r.confidence < s.auto_send_min_confidence:
            blockers.append(f"Confidence {r.confidence:.2f} below {s.auto_send_min_confidence:.2f}")
        if t.intent not in s.auto_send_intents:
            blockers.append(f"Intent '{t.intent}' is not on the auto-send list")
        if ctx.draft.human_actions:
            blockers.append("Reply depends on staff actions: " + "; ".join(ctx.draft.human_actions))
        if blockers:
            return Decision(action="human_review", reasons=blockers)
        return Decision(action="auto_send", reasons=[f"Approved with confidence {r.confidence:.2f}"])

    # ================================================================== learn from staff
    def feedback(self, fb: FeedbackIn) -> dict:
        run = self.memory.get_run(fb.run_id)
        if not run:
            raise NotFound(fb.run_id)
        email = run["email"]
        result = run["result"]
        draft = (result.get("draft") or {}).get("body") or ""
        intent = (result.get("triage") or {}).get("intent")
        customer_text = f"Subject: {email.get('subject', '')}\n\n{email.get('body', '')}"

        if fb.send and fb.action != "reject" and not self.settings.send_webhook_url:
            raise ValueError("Sending is not configured: set SEND_WEBHOOK_URL")
        if fb.action == "correct" and not fb.final_reply:
            raise ValueError("final_reply is required when action is 'correct'")

        out: dict = {"run_id": fb.run_id, "action": fb.action, "exemplar_id": None, "learning": None,
                     "sent": False}
        if fb.send and fb.action != "reject":
            # Send first: if delivery fails, nothing is recorded and staff can retry.
            self._send(run, fb.final_reply if fb.action == "correct" else draft)
            out["sent"] = True

        if fb.action == "approve":
            if draft:
                out["exemplar_id"] = self.memory.add_exemplar(
                    intent=intent, customer_text=customer_text, reply_text=draft, source="approved",
                    run_id=fb.run_id)
        elif fb.action == "correct":
            out["exemplar_id"] = self.memory.add_exemplar(
                intent=intent, customer_text=customer_text, reply_text=fb.final_reply, source="corrected",
                run_id=fb.run_id)

        if fb.action == "correct" or (fb.action == "reject" and fb.comment):
            learned = self.learning.from_correction(
                intent=intent, customer_text=customer_text, draft=draft, final_reply=fb.final_reply,
                comment=fb.comment, rules=self.memory.list_rules())
            out["learning"] = self._apply_learning(learned, source="correction", run_id=fb.run_id,
                                                   author=fb.reviewer)

        self.memory.add_correction(run_id=fb.run_id, action=fb.action, original_draft=draft,
                                   final_reply=fb.final_reply, comment=fb.comment, reviewer=fb.reviewer,
                                   learning=out["learning"])
        self.memory.set_feedback(fb.run_id, fb.action)
        return out

    def _send(self, run: dict, body: str) -> None:
        email, draft = run["email"], run["result"].get("draft") or {}
        subject = draft.get("subject") or f"Re: {email.get('subject', '')}"
        headers = {"X-Webhook-Secret": self.settings.send_webhook_secret or ""}
        resp = httpx.post(self.settings.send_webhook_url, headers=headers, timeout=30.0, json={
            "run_id": run["id"], "to_email": email.get("from_email"), "to_name": email.get("from_name"),
            "subject": subject, "body": body, "in_reply_to": email.get("message_id"),
            "thread_id": email.get("thread_id"),
        })
        resp.raise_for_status()

    def instruct(self, ins: InstructionIn) -> dict:
        learned = self.learning.from_instruction(text=ins.text, rules=self.memory.list_rules())
        # A direct staff instruction is already a decision, so its rules go live at once.
        return self._apply_learning(learned, source="instruction", author=ins.reviewer, force_active=True)

    def _apply_learning(self, learned: LearningResult, *, source: str, run_id: str | None = None,
                        author: str | None = None, force_active: bool = False) -> dict:
        status = "active" if (force_active or self.settings.learned_rules_auto_activate) else "pending"
        added = [
            {"id": self.memory.add_rule(text=r.text, scope=r.scope, status=status, source=source,
                                        run_id=run_id, author=author),
             "text": r.text, "scope": r.scope, "status": status}
            for r in learned.new_rules
        ]
        if status == "active":
            retired = [rid for rid in learned.retire_rule_ids if self.memory.set_rule_status(rid, "retired")]
            return {"summary": learned.summary, "rules_added": added, "rules_retired": retired}
        # Approval mode: only suggest retirements; staff retire rules via /v1/memory/rules/{id}.
        return {"summary": learned.summary, "rules_added": added,
                "suggested_retirements": learned.retire_rule_ids}
