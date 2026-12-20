"""Stripe: customer, charges, subscriptions and invoices. Use a restricted read-only key."""

from __future__ import annotations

from typing import Any

from .base import Connector, Tool, env

API = "https://api.stripe.com/v1"


def _money(amount: int | None, currency: str | None) -> str | None:
    return None if amount is None else f"{amount / 100:.2f} {(currency or '').upper()}"


class StripeConnector(Connector):
    name = "stripe"
    description = "Card payments, refunds, subscriptions and invoices"
    required_env = ("STRIPE_API_KEY",)

    @property
    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {env('STRIPE_API_KEY')}"}

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="stripe_customer_billing",
                description="Stripe billing overview for an email: recent charges (with refunds), subscriptions, invoices.",
                properties={"email": {"type": "string", "description": "Customer email"}},
                live=self._live_customer, demo=self._demo_customer,
            ),
            Tool(
                name="stripe_get_payment",
                description="Get one Stripe object by id: charge (ch_), payment intent (pi_) or invoice (in_).",
                properties={"payment_id": {"type": "string"}},
                live=self._live_payment, demo=self._demo_payment,
            ),
        ]

    # live -------------------------------------------------------------------
    def _live_customer(self, args: dict) -> Any:
        email = args["email"].replace("'", "")
        found = self.get_json(f"{API}/customers/search", headers=self._headers,
                              params={"query": f"email:'{email}'", "limit": 1})
        if not found.get("data"):
            return {"customer": None}
        cust = found["data"][0]
        cid = cust["id"]
        charges = self.get_json(f"{API}/charges", headers=self._headers, params={"customer": cid, "limit": 5})
        subs = self.get_json(f"{API}/subscriptions", headers=self._headers,
                             params={"customer": cid, "status": "all", "limit": 5})
        invoices = self.get_json(f"{API}/invoices", headers=self._headers, params={"customer": cid, "limit": 5})
        return {
            "customer": {"id": cid, "email": cust.get("email"), "name": cust.get("name"),
                         "created": cust.get("created"), "delinquent": cust.get("delinquent")},
            "charges": [{"id": c["id"], "amount": _money(c.get("amount"), c.get("currency")),
                         "status": c.get("status"), "created": c.get("created"),
                         "refunded": c.get("refunded"),
                         "amount_refunded": _money(c.get("amount_refunded"), c.get("currency")),
                         "description": c.get("description"),
                         "failure_message": c.get("failure_message")} for c in charges.get("data", [])],
            "subscriptions": [{"id": s["id"], "status": s.get("status"),
                               "cancel_at_period_end": s.get("cancel_at_period_end"),
                               "current_period_end": s.get("current_period_end"),
                               "plan": [i.get("price", {}).get("nickname") or i.get("price", {}).get("id")
                                        for i in s.get("items", {}).get("data", [])]}
                              for s in subs.get("data", [])],
            "invoices": [{"id": i["id"], "number": i.get("number"), "status": i.get("status"),
                          "total": _money(i.get("total"), i.get("currency")), "created": i.get("created")}
                         for i in invoices.get("data", [])],
        }

    def _live_payment(self, args: dict) -> Any:
        pid = args["payment_id"].strip()
        path = {"ch_": "charges", "pi_": "payment_intents", "in_": "invoices"}.get(pid[:3])
        if not path:
            return {"error": "Unknown Stripe id prefix; expected ch_, pi_ or in_"}
        obj = self.get_json(f"{API}/{path}/{pid}", headers=self._headers)
        keep = ("id", "object", "status", "amount", "amount_refunded", "currency", "created",
                "description", "refunded", "total", "number", "failure_message")
        return {k: obj.get(k) for k in keep if k in obj}

    # demo -------------------------------------------------------------------
    def _demo_customer(self, args: dict) -> Any:
        for c in self.demo_data.get("customers", []):
            if self.match(c["customer"].get("email"), args["email"]):
                return c
        return {"customer": None}

    def _demo_payment(self, args: dict) -> Any:
        for c in self.demo_data.get("customers", []):
            for ch in c.get("charges", []):
                if ch["id"] == args["payment_id"].strip():
                    return ch
        return {"error": "not found"}
