"""GoHighLevel (LeadConnector API v2): contact and opportunities. Uses a location/private-integration token."""

from __future__ import annotations

from typing import Any

from .base import Connector, Tool, env

API = "https://services.leadconnectorhq.com"


class GoHighLevelConnector(Connector):
    name = "gohighlevel"
    description = "Marketing CRM contact, tags and pipeline opportunities"
    required_env = ("GHL_TOKEN", "GHL_LOCATION_ID")

    @property
    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {env('GHL_TOKEN')}", "Version": "2021-07-28",
                "Accept": "application/json"}

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="gohighlevel_lookup_contact",
                description="Look up the customer in GoHighLevel by email: contact, tags and open opportunities.",
                properties={"email": {"type": "string", "description": "Customer email"}},
                live=self._live, demo=self._demo,
            )
        ]

    def _live(self, args: dict) -> Any:
        location = env("GHL_LOCATION_ID")
        found = self.get_json(f"{API}/contacts/search/duplicate", headers=self._headers,
                              params={"locationId": location, "email": args["email"]})
        contact = found.get("contact")
        if not contact:
            return {"contact": None}
        opps = self.get_json(f"{API}/opportunities/search", headers=self._headers,
                             params={"location_id": location, "contact_id": contact["id"]})
        return {
            "contact": {k: contact.get(k) for k in
                        ("id", "firstName", "lastName", "email", "phone", "tags", "source", "dateAdded")},
            "opportunities": [{k: o.get(k) for k in ("name", "status", "monetaryValue", "pipelineStageId",
                                                     "updatedAt")} for o in opps.get("opportunities", [])[:10]],
        }

    def _demo(self, args: dict) -> Any:
        for c in self.demo_data.get("contacts", []):
            if self.match(c["contact"].get("email"), args["email"]):
                return c
        return {"contact": None}
