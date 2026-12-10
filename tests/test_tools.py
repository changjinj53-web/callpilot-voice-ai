"""Tool handlers: booking, capacity guard, SMS dry run, FAQ, escalation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from app.tools import ToolContext, run_tool


def ctx_for(store, settings, caller="+821030003084") -> ToolContext:
    return ToolContext(store=store, settings=settings, call_sid="CA-test", caller_number=caller)


def tomorrow() -> str:
    return (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")


def test_check_availability_reports_requested_time(settings, store):
    ctx = ctx_for(store, settings)
    result = asyncio.run(
        run_tool("check_availability", {"date": tomorrow(), "party_size": 2, "preferred_time": "18:00"}, ctx)
    )
    assert result["ok"] is True
    assert result["requested_time"] == "18:00"
    assert result["requested_time_available"] is True
    assert "18:00" in result["alternatives"]


def test_check_availability_rejects_past_date(settings, store):
    ctx = ctx_for(store, settings)
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    result = asyncio.run(run_tool("check_availability", {"date": yesterday, "party_size": 2}, ctx))
    assert result["ok"] is False
    assert result["error"] == "invalid_date"


def test_booking_creates_reservation_and_sms(settings, store):
    ctx = ctx_for(store, settings)
    result = asyncio.run(
        run_tool(
            "book_reservation",
            {"name": "Changjin Jung", "phone": "010-3000-3084", "date": tomorrow(), "time": "18:00", "party_size": 2},
            ctx,
        )
    )
    assert result["ok"] is True
    code = result["confirmation_code"]
    assert code.startswith("CP-")
    assert result["phone_last4"] == "3084"
    assert result["sms"] == "queued_demo"  # no Twilio credentials in tests

    stored = store.find_reservation(code=code)
    assert stored is not None
    assert stored.name == "Changjin Jung"
    assert stored.phone == "+821030003084"
    assert store.outbox()[0]["status"] == "dry_run"
    assert code in store.outbox()[0]["body"]


def test_booking_refuses_full_slot(settings, store):
    when = tomorrow()
    for _ in range(settings.tables):
        asyncio.run(
            run_tool(
                "book_reservation",
                {"name": "Guest", "phone": "+821011112222", "date": when, "time": "19:00", "party_size": 2},
                ctx_for(store, settings),
            )
        )
    ctx = ctx_for(store, settings)
    result = asyncio.run(
        run_tool("book_reservation", {"name": "Late", "phone": "+821033334444", "date": when, "time": "19:00", "party_size": 2}, ctx)
    )
    assert result["ok"] is False
    assert result["error"] == "slot_taken"
    assert result["alternatives"]


def test_sms_only_to_caller(settings, store):
    ctx = ctx_for(store, settings)
    blocked = asyncio.run(run_tool("send_sms", {"body": "hi", "to": "+821099998888"}, ctx))
    assert blocked["ok"] is False
    assert blocked["error"] == "not_allowed"

    allowed = asyncio.run(run_tool("send_sms", {"body": "Directions attached."}, ctx))
    assert allowed["ok"] is True
    assert allowed["to_last4"] == "3084"


def test_faq_and_escalation(settings, store):
    ctx = ctx_for(store, settings)
    faq = asyncio.run(run_tool("lookup_faq", {"topic": "parking"}, ctx))
    assert faq["ok"] is True and "valet" in faq["answer"].lower()

    escalation = asyncio.run(run_tool("escalate_to_human", {"reason": "wants the owner"}, ctx))
    assert escalation["ok"] is True
    assert ctx.handoff_requested is True
    assert store.events("CA-test")[-1]["kind"] == "escalation"


def test_cancel_flow(settings, store):
    ctx = ctx_for(store, settings)
    booked = asyncio.run(
        run_tool(
            "book_reservation",
            {"name": "Cancel Me", "phone": "+821030003084", "date": tomorrow(), "time": "20:00", "party_size": 4},
            ctx,
        )
    )
    code = booked["confirmation_code"]
    cancelled = asyncio.run(run_tool("cancel_reservation", {"code": code}, ctx))
    assert cancelled["ok"] is True
    still_there = store.find_reservation(code=code)
    assert still_there is not None and still_there.status == "cancelled"
    assert store.reservations_on(tomorrow()) == []


def test_end_call_records_summary(settings, store):
    ctx = ctx_for(store, settings)
    store.start_call("CA-test", "+821030003084", "+8225550100")
    result = asyncio.run(run_tool("end_call", {"summary": "Booked one table.", "outcome": "booked"}, ctx))
    assert result["ok"] is True
    record = store.get_call("CA-test")
    assert record["outcome"] == "booked"
    assert record["summary"] == "Booked one table."
