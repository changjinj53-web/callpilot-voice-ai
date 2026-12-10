"""Table availability model.

A reservation holds a table for ``table_turn_minutes``. Two bookings may share
the same seating time as long as there are enough free tables for the overlap,
so the model checks occupancy across the whole turn instead of per slot.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_cls
from datetime import datetime, timedelta

from .config import Settings
from .store import Reservation, Store


@dataclass(frozen=True)
class Slot:
    time: str
    free_tables: int

    def as_dict(self) -> dict[str, object]:
        return {"time": self.time, "free_tables": self.free_tables}


def time_slots(settings: Settings) -> list[str]:
    """Every seating time the kitchen offers, e.g. 17:00 ... 21:30."""
    slots: list[str] = []
    current = datetime(2000, 1, 1, settings.open_hour, 0)
    last_seating = datetime(2000, 1, 1, settings.close_hour, 0) - timedelta(minutes=settings.slot_minutes)
    while current <= last_seating:
        slots.append(current.strftime("%H:%M"))
        current += timedelta(minutes=settings.slot_minutes)
    return slots


def tables_needed(party_size: int, settings: Settings) -> int:
    return max(1, -(-party_size // settings.seats_per_table))  # ceil division


def _overlap(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def occupancy(reservations: list[Reservation], settings: Settings, start: datetime) -> int:
    """Tables taken by reservations overlapping the turn that starts at ``start``."""
    end = start + timedelta(minutes=settings.table_turn_minutes)
    used = 0
    for reservation in reservations:
        if _overlap(start, end, reservation.start(), reservation.end(settings.table_turn_minutes)):
            used += tables_needed(reservation.party_size, settings)
    return used


def free_tables_at(reservations: list[Reservation], settings: Settings, start: datetime) -> int:
    return max(0, settings.tables - occupancy(reservations, settings, start))


def is_valid_date(settings: Settings, value: str, today: date_cls | None = None) -> bool:
    try:
        target = datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return False
    today = today or datetime.now().date()
    return today <= target <= today + timedelta(days=120)


def available_slots(
    store: Store,
    settings: Settings,
    on_date: str,
    party_size: int = 2,
    *,
    around: str | None = None,
    limit: int = 4,
) -> list[Slot]:
    """Seating times with room for ``party_size`` on ``on_date``.

    When ``around`` (HH:MM) is given, the closest times are returned first.
    """
    reservations = store.reservations_on(on_date)
    needed = tables_needed(party_size, settings)
    results: list[Slot] = []
    for slot_time in time_slots(settings):
        start = datetime.strptime(f"{on_date} {slot_time}", "%Y-%m-%d %H:%M")
        free = free_tables_at(reservations, settings, start)
        if free >= needed:
            results.append(Slot(slot_time, free))
    if around:
        target = slot_time_to_minutes(around)
        if target is not None:
            results.sort(key=lambda s: (abs(slot_time_to_minutes(s.time) - target), s.time))  # type: ignore[operator]
    return results[:limit]


def slot_time_to_minutes(value: str) -> int | None:
    try:
        hours, minutes = value.split(":")[:2]
        return int(hours) * 60 + int(minutes)
    except (AttributeError, ValueError):
        return None


def minutes_to_slot(minutes: int) -> str:
    minutes = max(0, min(minutes, 23 * 60 + 59))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def nearest_offered_time(settings: Settings, hhmm: str) -> str | None:
    """Snap a requested time to the closest seating time inside service hours."""
    wanted = slot_time_to_minutes(hhmm)
    if wanted is None:
        return None
    options = time_slots(settings)
    if not options:
        return None
    return min(options, key=lambda s: abs((slot_time_to_minutes(s) or 0) - wanted))
