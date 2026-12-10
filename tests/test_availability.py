"""Availability maths: service window, table turns, overlap."""

from __future__ import annotations

from datetime import datetime, timedelta

from app.availability import (
    available_slots,
    free_tables_at,
    nearest_offered_time,
    tables_needed,
    time_slots,
)
from app.store import Reservation


def _res(store, *, time: str, party: int, date: str, code: str = "") -> Reservation:
    return store.create_reservation(
        name="Test",
        phone="+821012345678",
        date=date,
        time=time,
        party_size=party,
        notes="",
        call_sid="test",
    )


def test_service_window(settings):
    slots = time_slots(settings)  # 17:00-22:00, 30 minute seatings
    assert slots[0] == "17:00"
    assert slots[-1] == "21:30"
    assert "18:00" in slots
    assert len(slots) == 10


def test_tables_needed(settings):
    assert tables_needed(1, settings) == 1
    assert tables_needed(settings.seats_per_table, settings) == 1
    assert tables_needed(settings.seats_per_table + 1, settings) == 2


def test_slot_listing_and_overlap(settings, store):
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    slots = available_slots(store, settings, tomorrow, 2, limit=20)
    assert [s.time for s in slots] == time_slots(settings)

    _res(store, time="18:00", party=2, date=tomorrow)
    assert free_tables_at(store.reservations_on(tomorrow), settings, datetime.fromisoformat(f"{tomorrow} 18:00")) == settings.tables - 1
    # A 90 minute turn covers the 18:30 and 19:00 seatings too...
    assert free_tables_at(store.reservations_on(tomorrow), settings, datetime.fromisoformat(f"{tomorrow} 19:00")) == settings.tables - 1
    # ...and the table is free again exactly when the turn ends.
    assert free_tables_at(store.reservations_on(tomorrow), settings, datetime.fromisoformat(f"{tomorrow} 19:30")) == settings.tables


def test_capacity_is_enforced(settings, store):
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    for index in range(settings.tables):
        _res(store, time="19:00", party=2, date=tomorrow)
    slots = available_slots(store, settings, tomorrow, 2, around="19:00", limit=20)
    assert "19:00" not in [s.time for s in slots]
    assert slots, "other times should still be free"


def test_times_are_snapped_to_service_window(settings):
    assert nearest_offered_time(settings, "18:10") == "18:00"
    assert nearest_offered_time(settings, "18:20") == "18:30"
    assert nearest_offered_time(settings, "23:00") == "21:30"
    assert nearest_offered_time(settings, "nonsense") is None
