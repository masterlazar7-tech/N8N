"""Read-only SQL access to the facts / ongoing-work database.

Point FACTS_DB_URL at any SQLAlchemy URL (Postgres, MySQL, SQLite...).
Use a database user that has SELECT rights only: the statement guard below is a
second line of defence, not the first.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

from ..config import Settings
from .base import Connector, Tool

MAX_ROWS = 50
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|truncate|grant|revoke|attach|detach|pragma|"
    r"copy|merge|call|exec|execute|vacuum|reindex|lock|set)\b",
    re.IGNORECASE,
)


def check_select(sql: str) -> str:
    stmt = sql.strip().rstrip(";").strip()
    if ";" in stmt:
        raise ValueError("Only one statement is allowed")
    if not re.match(r"^(select|with)\b", stmt, re.IGNORECASE):
        raise ValueError("Only SELECT queries are allowed")
    if _FORBIDDEN.search(stmt):
        raise ValueError("Query contains a forbidden keyword")
    return stmt


class FactsDbConnector(Connector):
    name = "facts_db"
    description = "Internal database: ongoing work, known issues, shipping delays, backorders, account notes"

    def __init__(self, settings: Settings, http=None) -> None:
        super().__init__(settings, http)
        self._engine: Engine | None = None

    @property
    def mode(self) -> str:
        return "live" if self.settings.resolved_facts_db_url else "off"

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            url = self.settings.resolved_facts_db_url
            if url.startswith("sqlite:///"):
                # open SQLite files read-only
                url = f"sqlite:///file:{url[len('sqlite:///'):]}?mode=ro&uri=true"
            self._engine = create_engine(url, future=True)
        return self._engine

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="facts_db_schema",
                description="List the tables and columns of the internal facts database. Call before querying it.",
                properties={}, live=self._schema, demo=self._schema,
            ),
            Tool(
                name="facts_db_query",
                description=(f"Run one read-only SQL SELECT on the internal facts database "
                             f"(max {MAX_ROWS} rows). Use bound-looking literal values only."),
                properties={"sql": {"type": "string", "description": "A single SELECT statement"}},
                live=self._query, demo=self._query,
            ),
        ]

    def _schema(self, args: dict) -> Any:
        insp = inspect(self.engine)
        return {t: [c["name"] for c in insp.get_columns(t)] for t in insp.get_table_names()}

    def _query(self, args: dict) -> Any:
        stmt = check_select(args["sql"])
        with self.engine.connect() as conn:
            result = conn.execute(text(stmt))
            cols = list(result.keys())
            rows = result.fetchmany(MAX_ROWS + 1)
        out = [dict(zip(cols, r)) for r in rows[:MAX_ROWS]]
        return {"rows": out, "truncated": len(rows) > MAX_ROWS}
