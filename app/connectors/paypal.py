"""PayPal REST: orders and transactions (client-credentials OAuth)."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any

from .base import Connector, Tool, env


class PayPalConnector(Connector):
    name = "paypal"
    description = "PayPal orders, captures and transaction status"
    required_env = ("PAYPAL_CLIENT_ID", "PAYPAL_CLIENT_SECRET")

    _token: str | None = None
    _token_expiry: float = 0.0
    _lock = Lock()

    @property
    def _api(self) -> str:
        return ("https://api-m.paypal.com" if (env("PAYPAL_ENV") or "live") == "live"
                else "https://api-m.sandbox.paypal.com")

    def _headers(self) -> dict:
        with self._lock:
            if not self._token or time.time() > self._token_expiry - 60:
                resp = self.http.post(f"{self._api}/v1/oauth2/token",
                                      auth=(env("PAYPAL_CLIENT_ID"), env("PAYPAL_CLIENT_SECRET")),
                                      data={"grant_type": "client_credentials"})
                resp.raise_for_status()
                body = resp.json()
                self._token = body["access_token"]
                self._token_expiry = time.time() + int(body.get("expires_in", 300))
        return {"Authorization": f"Bearer {self._token}"}

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="paypal_get_transaction",
                description="Look up a PayPal transaction by its id (searches the last 31 days).",
                properties={"transaction_id": {"type": "string"}},
                live=self._live_txn, demo=self._demo_txn,
            ),
            Tool(
                name="paypal_get_order",
                description="Get a PayPal checkout order by its order id.",
                properties={"order_id": {"type": "string"}},
                live=self._live_order, demo=self._demo_order,
            ),
        ]

    def _live_txn(self, args: dict) -> Any:
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=31)  # the reporting API caps a search window at 31 days
        body = self.get_json(
            f"{self._api}/v1/reporting/transactions", headers=self._headers(),
            params={"transaction_id": args["transaction_id"], "fields": "transaction_info,payer_info",
                    "start_date": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "end_date": end.strftime("%Y-%m-%dT%H:%M:%SZ")},
        )
        rows = body.get("transaction_details", [])
        if not rows:
            return {"transaction": None, "note": "Not found in the last 31 days"}
        info = rows[0].get("transaction_info", {})
        return {"transaction": {k: info.get(k) for k in (
            "transaction_id", "transaction_status", "transaction_amount", "transaction_initiation_date",
            "transaction_event_code", "transaction_subject")}}

    def _live_order(self, args: dict) -> Any:
        o = self.get_json(f"{self._api}/v2/checkout/orders/{args['order_id']}", headers=self._headers())
        return {"id": o.get("id"), "status": o.get("status"), "create_time": o.get("create_time"),
                "purchase_units": [{"amount": u.get("amount"), "description": u.get("description"),
                                    "captures": [{"id": c.get("id"), "status": c.get("status"),
                                                  "amount": c.get("amount")}
                                                 for c in (u.get("payments") or {}).get("captures", [])],
                                    "refunds": (u.get("payments") or {}).get("refunds", [])}
                                   for u in o.get("purchase_units", [])]}

    def _demo_txn(self, args: dict) -> Any:
        for t in self.demo_data.get("transactions", []):
            if t["transaction_id"] == args["transaction_id"].strip():
                return {"transaction": t}
        return {"transaction": None}

    def _demo_order(self, args: dict) -> Any:
        for o in self.demo_data.get("orders", []):
            if o["id"] == args["order_id"].strip():
                return o
        return {"error": "not found"}
