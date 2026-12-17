"""HTTP surface: health, availability API, webhooks, dashboard."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def client(settings, store, brain):
    app = create_app(settings=settings, store=store, brain=brain)
    with TestClient(app) as test_client:
        yield test_client


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["brain"] == "simulator"


def test_twiml_webhook(client):
    response = client.post("/twilio/voice", data={"CallSid": "CA-http-1", "From": "+821030003084", "To": "+8225550100"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    assert "wss://callpilot.example.com/ws" in response.text


def test_signature_enforced_when_token_present(settings, store, brain):
    from dataclasses import replace

    guarded = replace(settings, validate_signature=True, twilio_auth_token="secret")
    app = create_app(settings=guarded, store=store, brain=brain)
    with TestClient(app) as guarded_client:
        denied = guarded_client.post("/twilio/voice", data={"CallSid": "CA-http-2"})
        assert denied.status_code == 403


def test_availability_endpoint(client, settings):
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    response = client.get("/api/availability", params={"date": tomorrow, "party_size": 2})
    assert response.status_code == 200
    body = response.json()
    assert body["service_hours"] == ["17:00", "21:30"]
    assert len(body["available"]) == 10

    bad = client.get("/api/availability", params={"date": "1999-01-01", "party_size": 2})
    assert bad.status_code == 400


def test_showcase_renders(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "dSJNeUFiOrI" in response.text
    assert "실제 AI 예약 통화 대화 예시" in response.text
    assert "check_availability" in response.text


def test_dashboard_renders(client):
    response = client.get("/admin")
    assert response.status_code == 200
    assert "CallPilot" in response.text
    assert "Today's reservations" in response.text


def test_twiml_derives_public_url_when_unset(settings, store, brain):
    """A fresh ngrok tunnel should work without editing .env."""
    from dataclasses import replace

    local = replace(settings, public_base_url="")
    app = create_app(settings=local, store=store, brain=brain)
    with TestClient(app, base_url="https://demo.ngrok.app") as tunnel_client:
        response = tunnel_client.post("/twilio/voice", data={"CallSid": "CA-http-3"})
    assert response.status_code == 200
    assert 'url="wss://demo.ngrok.app/ws"' in response.text
    assert 'action="https://demo.ngrok.app/twilio/handoff"' in response.text
