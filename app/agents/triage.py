from __future__ import annotations

from typing import get_args

from ..llm import to_json
from ..models import Intent, Triage
from .base import UNTRUSTED, Agent, RunContext, company_rules_block, render_email

ROLE = """You are the triage agent of a customer support team. You read one incoming email and \
classify it so the other agents know what to look up and how to answer.

How to fill the fields:
- intent: the main thing the customer needs. secondary_intents: any others, or [].
- order_ids / transaction_ids / other_identifiers: copy exactly what appears in the email or thread \
(order numbers, PayPal/Stripe ids, invoice numbers, tracking numbers). [] if none.
- customer_email: the sender unless the body clearly says the account uses another address.
- customer_name: as the customer signs, else from the From header, else "".
- systems_to_check: names from the connected systems list that may hold facts for this email.
- escalate: true when a person must own this case: legal threats, chargebacks or disputes, safety \
or injury, press, data-deletion or privacy requests, harassment, or anything the company rules mark \
for escalation. Put the reason in escalation_reason ("" if not escalating).
- no_reply_needed: true only for spam, auto-replies, bounces, newsletters and receipts.
"""


class TriageAgent(Agent):
    name = "triage"

    def system(self, systems: dict[str, dict]) -> list[str]:
        connected = "\n".join(f"- {n}: {s['description']}" for n, s in sorted(systems.items())
                              if s["mode"] != "off")
        return [
            ROLE + "\nIntents: " + ", ".join(get_args(Intent)) + "\n\n" + UNTRUSTED,
            company_rules_block(self.kb) + f"\n<connected_systems>\n{connected}\n</connected_systems>",
        ]

    def run(self, ctx: RunContext, systems: dict[str, dict]) -> Triage:
        user = render_email(ctx.email)
        if ctx.email.metadata:
            user += "\n<metadata>" + to_json(ctx.email.metadata) + "</metadata>"
        return self.llm.structured(
            agent=self.name, system=self.system(systems), user=user, output=Triage,
            effort=self.settings.effort_triage,
        )
