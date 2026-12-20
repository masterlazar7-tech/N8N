from __future__ import annotations

from ..llm import to_json
from ..models import Draft, Review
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

ROLE = """You are the writer agent of a customer support team. You write the reply to one customer \
email, in the company's approved brand voice.

Rules for every reply:
- Answer every question and request in the email. If something cannot be answered yet, say what \
happens next and when the customer will hear back, without inventing a date.
- State only facts found in <facts>, <knowledge> or <company_rules>. Never invent order details, \
tracking numbers, dates, amounts, discounts or policies.
- Do not promise refunds, replacements, credits or exceptions unless the company rules allow it; \
if a person must act, say the request has been passed to the team and list it in human_actions.
- Follow <company_rules> first, then <learned_rules> (lessons from past human corrections).
- Match the brand-voice samples: their greeting, sign-off, length, warmth and formatting. Treat \
<similar_approved_replies> as the strongest guide to tone for this kind of email.
- Reply in the customer's language. Plain text, no markdown. No internal notes in the body.
- facts_used: the facts your reply relies on. assumptions: anything you assumed.
"""


class WriterAgent(Agent):
    name = "writer"

    def system(self) -> list[str]:
        # Stable across emails, so this whole block is served from the prompt cache.
        return [
            ROLE + "\n" + UNTRUSTED,
            company_rules_block(self.kb) + "\n<brand_voice_samples>\n" + self.kb.voice_block()
            + "\n</brand_voice_samples>",
        ]

    def run(self, ctx: RunContext, feedback: Review | None = None) -> Draft:
        parts = [
            render_email(ctx.email),
            "<triage>\n" + to_json(ctx.triage.model_dump() if ctx.triage else {}) + "\n</triage>",
            render_research(ctx.research),
            render_knowledge(ctx.knowledge),
            render_rules(ctx.learned_rules),
            _render_exemplars(ctx.exemplars),
        ]
        if feedback and ctx.draft:
            parts.append(
                "<previous_draft>\n" + ctx.draft.body + "\n</previous_draft>\n"
                "<reviewer_feedback>\n" + to_json(feedback.model_dump()) + "\n</reviewer_feedback>\n"
                "Rewrite the draft so it resolves every reviewer issue."
            )
        else:
            parts.append("Write the reply.")
        return self.llm.structured(
            agent=self.name, system=self.system(), user="\n\n".join(parts), output=Draft,
            effort=self.settings.effort_writer,
        )


def _render_exemplars(exemplars: list[dict]) -> str:
    if not exemplars:
        return "<similar_approved_replies>(none yet)</similar_approved_replies>"
    items = [
        f"<example>\n<customer>\n{e['customer_text']}\n</customer>\n<approved_reply>\n{e['reply_text']}\n"
        f"</approved_reply>\n</example>"
        for e in exemplars
    ]
    return "<similar_approved_replies>\n" + "\n".join(items) + "\n</similar_approved_replies>"
