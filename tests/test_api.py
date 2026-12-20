from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app import api


@pytest.fixture
def client(pipeline, monkeypatch):
    monkeypatch.setattr(api, "get_settings", lambda: replace(pipeline.settings, service_api_key="secret"))
    api.app.dependency_overrides[api.get_pipeline] = lambda: pipeline
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


H = {"X-API-Key": "secret"}
EMAIL = {"message_id": "<m1>", "from_email": "jane.doe@example.com", "subject": "Order?",
         "body": "Where is order 10452?"}


def test_requires_api_key(client):
    assert client.post("/v1/process", json=EMAIL).status_code == 401
    assert client.post("/v1/process", json=EMAIL, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/health").status_code == 200


def test_process_feedback_and_inspect(client):
    res = client.post("/v1/process", json=EMAIL, headers=H)
    assert res.status_code == 200
    body = res.json()
    assert body["decision"]["action"] == "human_review" and body["draft"]["body"]

    run_id = body["run_id"]
    assert client.get(f"/v1/runs/{run_id}", headers=H).json()["result"]["run_id"] == run_id
    assert client.get("/v1/runs", headers=H).json()[0]["id"] == run_id

    fb = client.post("/v1/feedback", headers=H, json={"run_id": run_id, "action": "correct",
                                                      "final_reply": "Edited reply", "comment": "tone"})
    assert fb.status_code == 200
    rule_id = fb.json()["learning"]["rules_added"][0]["id"]
    assert client.post(f"/v1/memory/rules/{rule_id}?status=active", headers=H).status_code == 200
    assert client.get("/v1/memory/rules?status=active", headers=H).json()[0]["id"] == rule_id

    status = client.get("/v1/status", headers=H).json()
    assert status["memory"]["exemplars"] == 1 and status["connectors"]["woocommerce"]["mode"] == "demo"


def test_feedback_unknown_run_is_404(client):
    r = client.post("/v1/feedback", headers=H, json={"run_id": "nope", "action": "approve"})
    assert r.status_code == 404


def test_review_page_served(client):
    assert "Support replies" in client.get("/review").text
