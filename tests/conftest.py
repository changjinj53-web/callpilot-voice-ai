"""Shared pytest fixtures."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.agent import SimulatorBrain
from app.config import Settings
from app.store import Store


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return replace(
        Settings(),
        database_path=str(tmp_path / "test.db"),
        public_base_url="https://callpilot.example.com",
        twilio_account_sid="",
        twilio_auth_token="",
        validate_signature=False,
        token_delay_ms=0,
        business_name="Hanok Grill",
        llm_provider="simulator",
    )


@pytest.fixture()
def store(settings) -> Store:
    store = Store(settings.database_path)
    yield store
    store.close()


@pytest.fixture()
def brain() -> SimulatorBrain:
    return SimulatorBrain()
