"""Runtime settings, read once from the environment (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def _bool(name: str, default: bool) -> bool:
    value = _env(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def _list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in (_env(name, default) or "").split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    # --- Claude -----------------------------------------------------------
    model: str = field(default_factory=lambda: _env("CLAUDE_MODEL", "claude-opus-5-5"))
    # Effort per agent: low | medium | high | xhigh | max
    effort_triage: str = field(default_factory=lambda: _env("EFFORT_TRIAGE", "low"))
    effort_research: str = field(default_factory=lambda: _env("EFFORT_RESEARCH", "medium"))
    effort_writer: str = field(default_factory=lambda: _env("EFFORT_WRITER", "medium"))
    effort_reviewer: str = field(default_factory=lambda: _env("EFFORT_REVIEWER", "high"))
    effort_learning: str = field(default_factory=lambda: _env("EFFORT_LEARNING", "medium"))
    # Server-side refusal fallback (beta). Set to false on platforms that lack it.
    refusal_fallback: bool = field(default_factory=lambda: _bool("CLAUDE_REFUSAL_FALLBACK", True))

    # --- Service ----------------------------------------------------------
    service_api_key: str | None = field(default_factory=lambda: _env("SERVICE_API_KEY"))
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", str(BASE_DIR / "data"))))
    memory_db_url: str | None = field(default_factory=lambda: _env("MEMORY_DB_URL"))
    facts_db_url: str | None = field(default_factory=lambda: _env("FACTS_DB_URL"))

    # demo = connectors without credentials answer from data/demo fixtures
    # live = connectors without credentials are switched off
    connector_mode: str = field(default_factory=lambda: _env("CONNECTOR_MODE", "demo"))

    # --- Pipeline behaviour ----------------------------------------------
    max_research_turns: int = field(default_factory=lambda: int(_env("MAX_RESEARCH_TURNS", "8")))
    max_revisions: int = field(default_factory=lambda: int(_env("MAX_REVISIONS", "2")))
    auto_send_enabled: bool = field(default_factory=lambda: _bool("AUTO_SEND_ENABLED", False))
    auto_send_min_confidence: float = field(
        default_factory=lambda: float(_env("AUTO_SEND_MIN_CONFIDENCE", "0.85"))
    )
    auto_send_intents: list[str] = field(
        default_factory=lambda: _list("AUTO_SEND_INTENTS", "order_status,product_question,general_question")
    )
    # n8n webhook that sends a reply approved on the review page (workflow 2). Optional.
    send_webhook_url: str | None = field(default_factory=lambda: _env("SEND_WEBHOOK_URL"))
    send_webhook_secret: str | None = field(default_factory=lambda: _env("SEND_WEBHOOK_SECRET"))
    # Learned rules go live at once (true) or wait for approval in /v1/memory/rules (false)
    learned_rules_auto_activate: bool = field(
        default_factory=lambda: _bool("LEARNED_RULES_AUTO_ACTIVATE", False)
    )

    @property
    def knowledge_dir(self) -> Path:
        return self.data_dir / "knowledge"

    @property
    def brand_voice_dir(self) -> Path:
        return self.data_dir / "brand_voice"

    @property
    def demo_dir(self) -> Path:
        return self.data_dir / "demo"

    @property
    def resolved_memory_db_url(self) -> str:
        return self.memory_db_url or f"sqlite:///{(self.data_dir / 'memory.db').as_posix()}"

    @property
    def resolved_facts_db_url(self) -> str | None:
        if self.facts_db_url:
            return self.facts_db_url
        if self.connector_mode == "demo":
            return f"sqlite:///{(self.data_dir / 'demo' / 'facts.db').as_posix()}"
        return None


def get_settings() -> Settings:
    return Settings()
