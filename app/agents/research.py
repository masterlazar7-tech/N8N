from __future__ import annotations

from ..connectors import ConnectorRegistry
from ..llm import to_json
from ..models import ResearchReport
from .base import UNTRUSTED, Agent, RunContext, render_email

ROLE = """You are the research agent of a customer support team. Before anyone replies, you gather \
the facts needed to answer the email, using the read-only tools for the company's systems.

How to work:
- Start with the systems the triage suggests; look the customer up by email and by every order, \
payment or transaction id they gave. Call independent lookups in parallel.
- Check the internal facts database (schema first) for ongoing work that may explain the problem: \
known issues, shipping delays, backorders, outages.
- Search the knowledge base when the email asks about products, policies or procedures.
- Stop as soon as you can answer the email; don't query systems that cannot help.

What to report:
- facts: only what a tool actually returned, one fact per entry, with the tool name as source. \
Include exact values (statuses, dates, amounts, tracking numbers). Never infer or invent.
- customer_profile: a short cross-system summary of who this customer is, or "".
- open_questions: what you could not confirm (e.g. "No order found for this email").
- human_actions: things only a person can do (refunds, address changes, cancellations).
"""


class ResearchAgent(Agent):
    name = "research"

    def __init__(self, settings, llm, kb, registry: ConnectorRegistry) -> None:
        super().__init__(settings, llm, kb)
        self.registry = registry

    def run(self, ctx: RunContext) -> ResearchReport:
        triage = ctx.triage.model_dump() if ctx.triage else {}
        user = (render_email(ctx.email) + "\n<triage>\n" + to_json(triage) + "\n</triage>\n"
                "Gather the facts needed to answer this email.")
        return self.llm.tool_loop(
            agent=self.name,
            system=[ROLE + "\n" + UNTRUSTED],
            user=user,
            output=ResearchReport,
            effort=self.settings.effort_research,
            tools=self.registry.tool_specs(),  # full, sorted list: keeps the cached prefix stable
            execute=self.registry.execute,
            max_turns=self.settings.max_research_turns,
        )
