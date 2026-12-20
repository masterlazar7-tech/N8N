from __future__ import annotations

from ..llm import to_json
from ..models import Review
from .base import (
    UNTRUSTED,
    Agent,
    RunContext,
    company_rules_block,
    render_email,
    render_knowledge,
    render_research,
    render_rules,
)

ROLE = """You are the quality reviewer of a customer support team. You check a draft reply before \
it can reach a customer. You did not write it; be strict.

Check, in this order:
1. unsupported_claim: every factual statement (status, date, amount, tracking, policy, product \
detail) must be backed by <facts>, <knowledge> or <company_rules>. Quote the claim in the issue.
2. policy_violation: anything against <company_rules> or <learned_rules>, including promises of \
refunds, credits or exceptions that the rules do not allow.
3. missing_answer: a question or request in the email that the draft ignores.
4. privacy: data about anyone other than the sender, internal notes, system names or ids that \
should not be shared.
5. tone: does it match the brand-voice samples (greeting, sign-off, warmth, length)?

Verdict:
- approve: no issues that matter; it could be sent as is.
- revise: fixable issues; explain in notes_for_writer exactly what to change.
- escalate: a person must handle it (the facts are missing or contradictory, the customer is \
threatening legal action, the request needs a decision only staff can make).
confidence: 0.0-1.0, how safe it is to send this draft unedited. Be calibrated: below 0.7 when any \
fact is uncertain.
"""


class ReviewerAgent(Agent):
    name = "reviewer"

    def system(self) -> list[str]:
        return [
            ROLE + "\n" + UNTRUSTED,
            company_rules_block(self.kb) + "\n<brand_voice_samples>\n" + self.kb.voice_block()
            + "\n</brand_voice_samples>",
        ]

    def run(self, ctx: RunContext) -> Review:
        user = "\n\n".join([
            render_email(ctx.email),
            "<triage>\n" + to_json(ctx.triage.model_dump() if ctx.triage else {}) + "\n</triage>",
            render_research(ctx.research),
            render_knowledge(ctx.knowledge),
            render_rules(ctx.learned_rules),
            "<draft>\nSubject: " + ctx.draft.subject + "\n\n" + ctx.draft.body + "\n</draft>",
            "<draft_notes>\n" + to_json({"facts_used": ctx.draft.facts_used,
                                          "assumptions": ctx.draft.assumptions,
                                          "human_actions": ctx.draft.human_actions}) + "\n</draft_notes>",
            "Review the draft.",
        ])
        return self.llm.structured(
            agent=self.name, system=self.system(), user=user, output=Review,
            effort=self.settings.effort_reviewer,
        )
