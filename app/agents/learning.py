from __future__ import annotations

from ..models import LearningResult
from .base import Agent

ROLE = """You are the learning agent of a customer support team. Support staff correct the AI's \
draft replies; you turn each correction into short, reusable rules so the same mistake is not \
made again.

Good rules:
- General: they apply to future emails, not just this one. No customer names, order numbers, \
amounts or dates unless the rule is about a fixed company value (e.g. "free shipping starts at $50").
- Concrete and checkable, one sentence each, phrased as an instruction ("Always...", "Never...", \
"When ..., ...").
- New: skip anything already covered by <existing_rules> or <company_rules>.
- scope: "global", or the single intent the rule is about when it only applies there.

If the correction only fixes a one-off fact, or you cannot tell why it was made, return no rules. \
If the correction shows an existing learned rule is wrong, put its id in retire_rule_ids. \
summary: one line on what you learned (or why nothing).
"""


class LearningAgent(Agent):
    name = "learning"

    def _existing(self, rules: list[dict]) -> str:
        lines = [f"[{r['id']}] ({r['scope']}, {r['status']}) {r['text']}" for r in rules
                 if r["status"] != "retired"]
        return "<existing_rules>\n" + ("\n".join(lines) or "(none)") + "\n</existing_rules>"

    def _system(self) -> list[str]:
        return [ROLE, f"<company_rules>\n{self.kb.rules or '(none provided)'}\n</company_rules>"]

    def from_correction(self, *, intent: str | None, customer_text: str, draft: str,
                        final_reply: str | None, comment: str | None, rules: list[dict]) -> LearningResult:
        user = "\n\n".join([
            f"<intent>{intent or 'unknown'}</intent>",
            f"<customer_email>\n{customer_text}\n</customer_email>",
            f"<ai_draft>\n{draft}\n</ai_draft>",
            f"<sent_reply>\n{final_reply or '(the draft was rejected; nothing was sent)'}\n</sent_reply>",
            f"<staff_comment>\n{comment or '(none)'}\n</staff_comment>",
            self._existing(rules),
            "Compare the AI draft with what staff sent and extract reusable rules.",
        ])
        return self.llm.structured(agent=self.name, system=self._system(), user=user,
                                   output=LearningResult, effort=self.settings.effort_learning)

    def from_instruction(self, *, text: str, rules: list[dict]) -> LearningResult:
        user = "\n\n".join([
            f"<staff_instruction>\n{text}\n</staff_instruction>",
            self._existing(rules),
            "A staff member gave this instruction directly. Turn it into one or more rules "
            "(keep its meaning exactly; split it only if it covers separate things).",
        ])
        return self.llm.structured(agent=self.name, system=self._system(), user=user,
                                   output=LearningResult, effort=self.settings.effort_learning)
