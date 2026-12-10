"""The offline brain end to end: a full booking conversation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from app.agent.simulator import extract_party_size, extract_time, spoken_code
from app.conversation import ConversationState


def make_state(store, settings) -> ConversationState:
    return ConversationState.create(
        call_sid="CA-dialogue",
        caller_number="+821030003084",
        store=store,
        settings=settings,
    )


def say(brain, state, line: str) -> str:
    async def collect() -> str:
        return "".join([chunk async for chunk in brain.respond(state, line)])

    return asyncio.run(collect())


def test_happy_path_booking(settings, store, brain):
    state = make_state(store, settings)
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")

    first = say(brain, state, "Hi, I'd like a table for two tomorrow at 6 pm")
    assert "6 PM" in first and "Shall I book" in first

    second = say(brain, state, "Yes, please")
    assert "name" in second.lower()

    third = say(brain, state, "It's Changjin Jung")
    assert "ending 3084" in third

    fourth = say(brain, state, "Yes")
    assert "You're all set" in fourth
    reservation = store.reservations_on(tomorrow)
    assert len(reservation) == 1
    assert reservation[0].name == "Changjin Jung"
    assert reservation[0].time == "18:00"
    assert reservation[0].party_size == 2
    assert store.outbox()[0]["status"] == "dry_run"
    assert state.outcome() == "booked"
    assert state.summary()


def test_alternatives_when_time_taken(settings, store, brain):
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    # Fill 18:00 completely.
    for _ in range(settings.tables):
        store.create_reservation(
            name="Block", phone="+821011112222", date=tomorrow, time="18:00", party_size=2, call_sid="seed"
        )
    state = make_state(store, settings)
    reply = say(brain, state, "Can I book a table for 2 tomorrow at six?")
    assert "taken" in reply.lower()
    assert "7:30 PM" in reply  # the first seating after the blocked turn


def test_faq_does_not_start_a_booking(settings, store, brain):
    state = make_state(store, settings)
    reply = say(brain, state, "Where are you located and is there parking?")
    assert "Dosan-daero" in reply or "valet" in reply.lower()
    assert state.ctx.collected.get("date") is None


def test_cancel_with_caller_id(settings, store, brain):
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    reservation = store.create_reservation(
        name="Changjin Jung", phone="+821030003084", date=tomorrow, time="19:00", party_size=4, call_sid="seed"
    )
    state = make_state(store, settings)
    question = say(brain, state, "I need to cancel my reservation")
    assert "Shall I cancel" in question
    done = say(brain, state, "Yes")
    assert "cancelled" in done.lower()
    cancelled = store.find_reservation(code=reservation.code)
    assert cancelled is not None and cancelled.status == "cancelled"


def test_human_escalation(settings, store, brain):
    state = make_state(store, settings)
    reply = say(brain, state, "I want to speak to a real person")
    assert "manager" in reply.lower()
    assert state.ctx.handoff_requested is True
    assert state.outcome() == "escalated"


def test_parser_helpers():
    assert extract_party_size("a table for 4 please") == 4
    assert extract_party_size("party of two") == 2
    assert extract_time("see you at 7:30 pm") == "19:30"
    assert extract_time("around eight") == "20:00"
    assert extract_time("six o'clock") == "18:00"
    assert extract_time("at six") == "18:00"
    assert spoken_code("CP-4K7Q") == "C P dash 4 K 7 Q"


def test_lookup_by_caller_id(settings, store, brain):
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    reservation = store.create_reservation(
        name="Changjin Jung", phone="+821030003084", date=tomorrow, time="19:30", party_size=4, call_sid="seed"
    )
    state = make_state(store, settings)
    reply = say(brain, state, "Can you check my reservation?")
    assert reservation.code.replace("CP-", "C P dash ") in reply or "confirmation code" in reply.lower()
    assert "7:30 PM" in reply


def test_lookup_without_a_booking(settings, store, brain):
    state = make_state(store, settings)
    reply = say(brain, state, "Do I have a reservation for tonight?")
    assert "don't see" in reply.lower()
