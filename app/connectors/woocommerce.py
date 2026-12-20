"""WooCommerce REST API v3 (orders)."""

from __future__ import annotations

from typing import Any

from .base import Connector, Tool, env


def _order_summary(o: dict) -> dict:
    return {
        "id": o.get("id"),
        "number": o.get("number"),
        "status": o.get("status"),
        "date_created": o.get("date_created"),
        "date_paid": o.get("date_paid"),
        "date_completed": o.get("date_completed"),
        "total": o.get("total"),
        "currency": o.get("currency"),
        "payment_method_title": o.get("payment_method_title"),
        "billing_email": (o.get("billing") or {}).get("email"),
        "shipping_country": (o.get("shipping") or {}).get("country"),
        "items": [{"name": i.get("name"), "quantity": i.get("quantity"), "total": i.get("total")}
                  for i in o.get("line_items", [])],
        "shipping_methods": [s.get("method_title") for s in o.get("shipping_lines", [])],
        "refunds": [{"id": r.get("id"), "total": r.get("total"), "reason": r.get("reason")}
                    for r in o.get("refunds", [])],
        "customer_note": o.get("customer_note"),
    }


class WooCommerceConnector(Connector):
    name = "woocommerce"
    description = "Store orders, items, shipping and refunds"
    required_env = ("WOOCOMMERCE_URL", "WOOCOMMERCE_KEY", "WOOCOMMERCE_SECRET")

    @property
    def _base(self) -> str:
        return env("WOOCOMMERCE_URL").rstrip("/") + "/wp-json/wc/v3"

    @property
    def _auth(self) -> tuple[str, str]:
        return (env("WOOCOMMERCE_KEY"), env("WOOCOMMERCE_SECRET"))

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="woocommerce_find_orders",
                description="Find the customer's most recent store orders by email address.",
                properties={"email": {"type": "string", "description": "Customer email"}},
                live=self._live_find, demo=self._demo_find,
            ),
            Tool(
                name="woocommerce_get_order",
                description="Get one store order by order number, with its notes (tracking is often in the notes).",
                properties={"order_id": {"type": "string", "description": "Order number, digits only"}},
                live=self._live_get, demo=self._demo_get,
            ),
        ]

    # live -------------------------------------------------------------------
    def _live_find(self, args: dict) -> Any:
        orders = self.get_json(f"{self._base}/orders", auth=self._auth,
                               params={"search": args["email"], "per_page": 5, "orderby": "date"})
        return [_order_summary(o) for o in orders]

    def _live_get(self, args: dict) -> Any:
        oid = "".join(ch for ch in args["order_id"] if ch.isdigit())
        order = self.get_json(f"{self._base}/orders/{oid}", auth=self._auth)
        notes = self.get_json(f"{self._base}/orders/{oid}/notes", auth=self._auth)
        out = _order_summary(order)
        out["notes"] = [{"date": n.get("date_created"), "note": n.get("note"),
                         "customer_note": n.get("customer_note")} for n in notes[:10]]
        return out

    # demo -------------------------------------------------------------------
    def _demo_find(self, args: dict) -> Any:
        return [o for o in self.demo_data.get("orders", []) if self.match(o.get("billing_email"), args["email"])]

    def _demo_get(self, args: dict) -> Any:
        oid = "".join(ch for ch in args["order_id"] if ch.isdigit())
        for o in self.demo_data.get("orders", []):
            if str(o.get("number")) == oid:
                return o
        return {"error": f"No order {oid}"}
