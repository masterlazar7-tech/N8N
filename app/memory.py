"""Long-term memory: runs, approved replies, learned rules and corrections.

SQLite by default; set MEMORY_DB_URL to a Postgres URL when several API workers
share one memory (e.g. postgresql+psycopg://user:pass@host/db).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
import logging
from typing import Any

from sqlalchemy import (
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    insert,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from .knowledge import BM25

log = logging.getLogger(__name__)
metadata = MetaData()

runs = Table(
    "runs",
    metadata,
    Column("id", String(40), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("message_id", String(512), unique=True, nullable=True),
    Column("from_email", String(320)),
    Column("subject", Text),
    Column("intent", String(64)),
    Column("status", String(32)),
    Column("action", String(32)),
    Column("feedback", String(32)),
    Column("email_json", Text),
    Column("result_json", Text),
)

exemplars = Table(
    "exemplars",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("run_id", String(40)),
    Column("intent", String(64)),
    Column("customer_text", Text, nullable=False),
    Column("reply_text", Text, nullable=False),
    Column("source", String(32)),  # approved | corrected | seeded
)

rules = Table(
    "rules",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("text", Text, nullable=False),
    Column("scope", String(64), nullable=False),  # global | <intent>
    Column("status", String(16), nullable=False),  # pending | active | retired
    Column("source", String(32)),  # correction | instruction
    Column("run_id", String(40)),
    Column("author", String(320)),
)

corrections = Table(
    "corrections",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("run_id", String(40)),
    Column("action", String(16)),
    Column("original_draft", Text),
    Column("final_reply", Text),
    Column("comment", Text),
    Column("reviewer", String(320)),
    Column("learning_json", Text),
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class MemoryStore:
    def __init__(self, url: str) -> None:
        kwargs: dict[str, Any] = {}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        self.engine = create_engine(url, future=True, **kwargs)
        metadata.create_all(self.engine)

    # ------------------------------------------------------------------ runs
    def find_run_by_message_id(self, message_id: str) -> dict | None:
        with self.engine.connect() as c:
            row = c.execute(select(runs).where(runs.c.message_id == message_id)).mappings().first()
        return dict(row) if row else None

    def save_run(self, run_id: str, email: dict, result: dict) -> None:
        triage = result.get("triage") or {}
        decision = result.get("decision") or {}
        try:
            self._insert_run(run_id, email, triage, decision, result)
        except IntegrityError:
            # The same message_id was processed concurrently; keep the first run, store this one unlinked.
            log.warning("duplicate message_id %s; storing run %s without it", email.get("message_id"), run_id)
            self._insert_run(run_id, {**email, "message_id": None}, triage, decision, result)

    def _insert_run(self, run_id: str, email: dict, triage: dict, decision: dict, result: dict) -> None:
        with self.engine.begin() as c:
            c.execute(
                insert(runs).values(
                    id=run_id,
                    created_at=_now(),
                    message_id=email.get("message_id"),
                    from_email=email.get("from_email"),
                    subject=email.get("subject"),
                    intent=triage.get("intent"),
                    status=result.get("status"),
                    action=decision.get("action"),
                    email_json=json.dumps(email, default=str),
                    result_json=json.dumps(result, default=str),
                )
            )

    def get_run(self, run_id: str) -> dict | None:
        with self.engine.connect() as c:
            row = c.execute(select(runs).where(runs.c.id == run_id)).mappings().first()
        if not row:
            return None
        out = dict(row)
        out["email"] = json.loads(out.pop("email_json") or "{}")
        out["result"] = json.loads(out.pop("result_json") or "{}")
        return out

    def list_runs(self, limit: int = 50) -> list[dict]:
        cols = [runs.c.id, runs.c.created_at, runs.c.from_email, runs.c.subject, runs.c.intent,
                runs.c.status, runs.c.action, runs.c.feedback]
        with self.engine.connect() as c:
            rows = c.execute(select(*cols).order_by(runs.c.created_at.desc()).limit(limit)).mappings()
            return [dict(r) for r in rows]

    def set_feedback(self, run_id: str, feedback: str) -> None:
        with self.engine.begin() as c:
            c.execute(update(runs).where(runs.c.id == run_id).values(feedback=feedback))

    # ------------------------------------------------------------------ exemplars
    def add_exemplar(self, *, intent: str | None, customer_text: str, reply_text: str,
                     source: str, run_id: str | None = None) -> int:
        with self.engine.begin() as c:
            res = c.execute(
                insert(exemplars).values(
                    created_at=_now(), run_id=run_id, intent=intent,
                    customer_text=customer_text, reply_text=reply_text, source=source,
                )
            )
            return int(res.inserted_primary_key[0])

    def similar_exemplars(self, query: str, intent: str | None, k: int = 3,
                          pool: int = 2000) -> list[dict]:
        """Most similar approved replies; same-intent ones get a boost."""
        with self.engine.connect() as c:
            rows = [dict(r) for r in c.execute(
                select(exemplars).order_by(exemplars.c.created_at.desc()).limit(pool)
            ).mappings()]
        if not rows:
            return []
        scores = BM25([r["customer_text"] for r in rows]).scores(query)
        ranked = sorted(
            zip(rows, scores),
            key=lambda rs: rs[1] * (1.5 if intent and rs[0]["intent"] == intent else 1.0),
            reverse=True,
        )
        return [r for r, s in ranked[:k] if s > 0]

    def count_exemplars(self) -> int:
        with self.engine.connect() as c:
            return len(c.execute(select(exemplars.c.id)).all())

    # ------------------------------------------------------------------ rules
    def add_rule(self, *, text: str, scope: str, status: str, source: str,
                 run_id: str | None = None, author: str | None = None) -> int:
        with self.engine.begin() as c:
            res = c.execute(
                insert(rules).values(created_at=_now(), text=text, scope=scope, status=status,
                                     source=source, run_id=run_id, author=author)
            )
            return int(res.inserted_primary_key[0])

    def list_rules(self, status: str | None = None) -> list[dict]:
        q = select(rules).order_by(rules.c.id)
        if status:
            q = q.where(rules.c.status == status)
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(q).mappings()]

    def active_rules(self, intent: str | None) -> list[dict]:
        return [r for r in self.list_rules("active") if r["scope"] in ("global", intent)]

    def set_rule_status(self, rule_id: int, status: str) -> bool:
        with self.engine.begin() as c:
            res = c.execute(update(rules).where(rules.c.id == rule_id).values(status=status))
            return res.rowcount > 0

    # ------------------------------------------------------------------ corrections
    def add_correction(self, *, run_id: str, action: str, original_draft: str | None,
                       final_reply: str | None, comment: str | None, reviewer: str | None,
                       learning: dict | None) -> int:
        with self.engine.begin() as c:
            res = c.execute(
                insert(corrections).values(
                    created_at=_now(), run_id=run_id, action=action, original_draft=original_draft,
                    final_reply=final_reply, comment=comment, reviewer=reviewer,
                    learning_json=json.dumps(learning) if learning else None,
                )
            )
            return int(res.inserted_primary_key[0])

    def list_corrections(self, limit: int = 50) -> list[dict]:
        with self.engine.connect() as c:
            rows = c.execute(
                select(corrections).order_by(corrections.c.id.desc()).limit(limit)
            ).mappings()
            return [dict(r) for r in rows]
