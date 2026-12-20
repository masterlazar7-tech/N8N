"""HubSpot CRM v3 (contacts and their tickets). Uses a private-app access token."""

from __future__ import annotations

from typing import Any

from .base import Connector, Tool, env

API = "https://api.hubapi.com"
CONTACT_PROPS = ["email", "firstname", "lastname", "company", "lifecyclestage", "hs_lead_status",
                 "createdate", "lastmodifieddate"]
TICKET_PROPS = ["subject", "content", "hs_pipeline_stage", "hs_ticket_priority", "createdate"]


class HubSpotConnector(Connector):
    name = "hubspot"
    description = "CRM contact record, lifecycle stage and support tickets"
    required_env = ("HUBSPOT_TOKEN",)

    @property
    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {env('HUBSPOT_TOKEN')}"}

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="hubspot_lookup_contact",
                description="Look up the customer's HubSpot contact and their recent support tickets by email.",
                properties={"email": {"type": "string", "description": "Customer email"}},
                live=self._live, demo=self._demo,
            )
        ]

    def _live(self, args: dict) -> Any:
        found = self.post_json(
            f"{API}/crm/v3/objects/contacts/search", headers=self._headers,
            json={"filterGroups": [{"filters": [
                {"propertyName": "email", "operator": "EQ", "value": args["email"]}]}],
                  "properties": CONTACT_PROPS, "limit": 1},
        )
        if not found.get("results"):
            return {"contact": None}
        contact = found["results"][0]
        assoc = self.get_json(f"{API}/crm/v4/objects/contacts/{contact['id']}/associations/tickets",
                              headers=self._headers)
        ticket_ids = [{"id": str(a["toObjectId"])} for a in assoc.get("results", [])][:10]
        tickets = []
        if ticket_ids:
            batch = self.post_json(f"{API}/crm/v3/objects/tickets/batch/read", headers=self._headers,
                                   json={"inputs": ticket_ids, "properties": TICKET_PROPS})
            tickets = [t.get("properties", {}) for t in batch.get("results", [])]
        return {"contact": contact.get("properties", {}), "tickets": tickets}

    def _demo(self, args: dict) -> Any:
        for c in self.demo_data.get("contacts", []):
            if self.match(c["contact"].get("email"), args["email"]):
                return c
        return {"contact": None}
