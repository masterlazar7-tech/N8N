"""HTTP API called by n8n (or any workflow tool, or the review page).

Run:  uvicorn app.api:app --host 0.0.0.0 --port 8000
Auth: send the SERVICE_API_KEY in the X-API-Key header.
"""

from __future__ import annotations

import hmac
import logging
from functools import lru_cache
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse

from .config import BASE_DIR, get_settings
from .connectors import ConnectorRegistry
from .knowledge import KnowledgeBase
from .llm import ClaudeLLM
from .memory import MemoryStore
from .models import EmailIn, FeedbackIn, InstructionIn, ProcessResult
from .orchestrator import NotFound, Pipeline

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("support-agents")

app = FastAPI(title="Support Reply Agents", version="1.0.0")


@lru_cache
def get_pipeline() -> Pipeline:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    kb = KnowledgeBase(settings.knowledge_dir, settings.brand_voice_dir)
    memory = MemoryStore(settings.resolved_memory_db_url)
    registry = ConnectorRegistry(settings, kb)
    if not settings.service_api_key:
        log.warning("SERVICE_API_KEY is not set: the API accepts unauthenticated requests")
    return Pipeline(settings, ClaudeLLM(settings), kb, memory, registry)


def require_key(x_api_key: str | None = Header(default=None)) -> None:
    expected = get_settings().service_api_key
    if expected and not (x_api_key and hmac.compare_digest(x_api_key, expected)):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


auth = [Depends(require_key)]


# ---------------------------------------------------------------------------- health / info
@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.get("/v1/status", dependencies=auth)
def status(pipeline: Pipeline = Depends(get_pipeline)) -> dict:
    s = pipeline.settings
    return {
        "model": s.model,
        "connector_mode": s.connector_mode,
        "connectors": pipeline.registry.status(),
        "knowledge": pipeline.kb.stats(),
        "memory": {"exemplars": pipeline.memory.count_exemplars(),
                   "active_rules": len(pipeline.memory.list_rules("active")),
                   "pending_rules": len(pipeline.memory.list_rules("pending"))},
        "send_via_webhook": bool(s.send_webhook_url),
        "auto_send": {"enabled": s.auto_send_enabled, "min_confidence": s.auto_send_min_confidence,
                      "intents": s.auto_send_intents},
    }


# ---------------------------------------------------------------------------- main flow
# Plain `def` endpoints run in FastAPI's thread pool, so emails are processed in parallel.
@app.post("/v1/process", dependencies=auth, response_model=ProcessResult)
def process(email: EmailIn, pipeline: Pipeline = Depends(get_pipeline)) -> ProcessResult:
    return pipeline.process(email)


@app.post("/v1/feedback", dependencies=auth)
def feedback(fb: FeedbackIn, pipeline: Pipeline = Depends(get_pipeline)) -> dict:
    try:
        return pipeline.feedback(fb)
    except NotFound:
        raise HTTPException(404, f"Unknown run {fb.run_id}")
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Send webhook failed: {exc}")


@app.post("/v1/memory/instructions", dependencies=auth)
def instruct(ins: InstructionIn, pipeline: Pipeline = Depends(get_pipeline)) -> dict:
    return pipeline.instruct(ins)


# ---------------------------------------------------------------------------- inspection
@app.get("/v1/runs", dependencies=auth)
def list_runs(limit: int = 50, pipeline: Pipeline = Depends(get_pipeline)) -> list[dict]:
    return pipeline.memory.list_runs(min(limit, 500))


@app.get("/v1/runs/{run_id}", dependencies=auth)
def get_run(run_id: str, pipeline: Pipeline = Depends(get_pipeline)) -> dict:
    run = pipeline.memory.get_run(run_id)
    if not run:
        raise HTTPException(404, "Unknown run")
    return run


@app.get("/v1/memory/rules", dependencies=auth)
def list_rules(status: str | None = None, pipeline: Pipeline = Depends(get_pipeline)) -> list[dict]:
    return pipeline.memory.list_rules(status)


@app.post("/v1/memory/rules/{rule_id}", dependencies=auth)
def set_rule(rule_id: int, status: Literal["active", "pending", "retired"],
             pipeline: Pipeline = Depends(get_pipeline)) -> dict:
    if not pipeline.memory.set_rule_status(rule_id, status):
        raise HTTPException(404, "Unknown rule")
    return {"id": rule_id, "status": status}


@app.get("/v1/memory/corrections", dependencies=auth)
def list_corrections(limit: int = 50, pipeline: Pipeline = Depends(get_pipeline)) -> list[dict]:
    return pipeline.memory.list_corrections(min(limit, 500))


@app.post("/v1/knowledge/reload", dependencies=auth)
def reload_knowledge(pipeline: Pipeline = Depends(get_pipeline)) -> dict:
    pipeline.kb.reload()
    return pipeline.kb.stats()


# ---------------------------------------------------------------------------- review page
@app.get("/review", include_in_schema=False)
def review_page() -> FileResponse:
    return FileResponse(BASE_DIR / "app" / "static" / "review.html")
