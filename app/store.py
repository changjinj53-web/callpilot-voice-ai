"""SQLite persistence: reservations, outbound SMS, and call records.

The demo keeps everything in one small SQLite file so a judge can run the
project with no external services. The same interface is what a production
deployment would implement against Postgres / DynamoDB.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    date TEXT NOT NULL,
    time TEXT NOT NULL,
    party_size INTEGER NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'confirmed',
    call_sid TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reservations_date ON reservations(date);

CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    to_number TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    provider_sid TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS calls (
    call_sid TEXT PRIMARY KEY,
    from_number TEXT NOT NULL DEFAULT '',
    to_number TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT 'in_progress',
    summary TEXT NOT NULL DEFAULT '',
    reservation_code TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_sid TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "CP-" + "".join(secrets.choice(alphabet) for _ in range(4))


@dataclass
class Reservation:
    code: str
    name: str
    phone: str
    date: str
    time: str
    party_size: int
    notes: str = ""
    status: str = "confirmed"
    call_sid: str = ""
    id: int | None = None
    created_at: str = ""

    def start(self) -> datetime:
        return datetime.strptime(f"{self.date} {self.time}", "%Y-%m-%d %H:%M")

    def end(self, table_turn_minutes: int = 90) -> datetime:
        return self.start() + timedelta(minutes=table_turn_minutes)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "phone": self.phone,
            "date": self.date,
            "time": self.time,
            "party_size": self.party_size,
            "notes": self.notes,
            "status": self.status,
            "call_sid": self.call_sid,
            "created_at": self.created_at,
        }


@dataclass
class CallRecord:
    call_sid: str
    from_number: str = ""
    to_number: str = ""
    started_at: str = field(default_factory=_now)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    outcome: str = "in_progress"
    summary: str = ""
    reservation_code: str = ""
    ended_at: str = ""


class Store:
    """Thread-safe SQLite store. One connection guarded by a lock (a call agent is I/O bound)."""

    def __init__(self, path: str = "callpilot.db") -> None:
        self.path = path
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    # ------------------------------------------------------------------ helpers
    def _connection(self) -> sqlite3.Connection:
        """Open and migrate on first use, so importing the app writes nothing."""
        with self._lock:
            if self._conn is None:
                self._conn = sqlite3.connect(self.path, check_same_thread=False)
                self._conn.row_factory = sqlite3.Row
                self._conn.executescript(SCHEMA)
                self._conn.commit()
            return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            conn = self._connection()
            cur = conn.execute(sql, tuple(params))
            conn.commit()
            return cur

    def _query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._connection().execute(sql, tuple(params)).fetchall())

    # ------------------------------------------------------------ reservations
    def reservations_on(self, date: str) -> list[Reservation]:
        rows = self._query(
            "SELECT * FROM reservations WHERE date = ? AND status = 'confirmed' ORDER BY time",
            (date,),
        )
        return [
            Reservation(
                id=r["id"],
                code=r["code"],
                name=r["name"],
                phone=r["phone"],
                date=r["date"],
                time=r["time"],
                party_size=r["party_size"],
                notes=r["notes"],
                status=r["status"],
                call_sid=r["call_sid"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def find_reservation(self, *, code: str | None = None, phone: str | None = None, date: str | None = None) -> Reservation | None:
        if code:
            rows = self._query("SELECT * FROM reservations WHERE code = ?", (code.upper(),))
        elif phone and date:
            rows = self._query(
                "SELECT * FROM reservations WHERE phone = ? AND date = ? AND status = 'confirmed' "
                "ORDER BY time DESC LIMIT 1",
                (phone, date),
            )
        elif phone:
            rows = self._query(
                "SELECT * FROM reservations WHERE phone = ? AND status = 'confirmed' "
                "ORDER BY created_at DESC LIMIT 1",
                (phone,),
            )
        else:
            return None
        if not rows:
            return None
        r = rows[0]
        return Reservation(
            id=r["id"],
            code=r["code"],
            name=r["name"],
            phone=r["phone"],
            date=r["date"],
            time=r["time"],
            party_size=r["party_size"],
            notes=r["notes"],
            status=r["status"],
            call_sid=r["call_sid"],
            created_at=r["created_at"],
        )

    def create_reservation(
        self,
        *,
        name: str,
        phone: str,
        date: str,
        time: str,
        party_size: int,
        notes: str = "",
        call_sid: str = "",
    ) -> Reservation:
        for _ in range(8):
            code = _new_code()
            try:
                cur = self._execute(
                    "INSERT INTO reservations (code, name, phone, date, time, party_size, notes, status, call_sid, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, 'confirmed', ?, ?)",
                    (code, name, phone, date, time, party_size, notes, call_sid, _now()),
                )
            except sqlite3.IntegrityError:
                continue
            return Reservation(
                id=cur.lastrowid,
                code=code,
                name=name,
                phone=phone,
                date=date,
                time=time,
                party_size=party_size,
                notes=notes,
                call_sid=call_sid,
                created_at=_now(),
            )
        raise RuntimeError("could not allocate a unique reservation code")

    def cancel_reservation(self, code: str) -> bool:
        cur = self._execute(
            "UPDATE reservations SET status = 'cancelled' WHERE code = ? AND status = 'confirmed'",
            (code.upper(),),
        )
        return cur.rowcount > 0

    # ----------------------------------------------------------------- outbox
    def add_outbox(self, to_number: str, body: str, status: str = "queued", provider_sid: str = "", error: str = "") -> int:
        cur = self._execute(
            "INSERT INTO outbox (to_number, body, status, provider_sid, error, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (to_number, body, status, provider_sid, error, _now()),
        )
        return int(cur.lastrowid)

    def outbox(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._query("SELECT * FROM outbox ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ calls
    def start_call(self, call_sid: str, from_number: str, to_number: str) -> None:
        self._execute(
            "INSERT OR IGNORE INTO calls (call_sid, from_number, to_number, started_at) VALUES (?, ?, ?, ?)",
            (call_sid, from_number, to_number, _now()),
        )

    def append_turn(self, call_sid: str, role: str, text: str) -> None:
        row = self._query("SELECT transcript FROM calls WHERE call_sid = ?", (call_sid,))
        transcript = json.loads(row[0]["transcript"]) if row else []
        transcript.append({"role": role, "text": text, "at": _now()})
        self._execute("UPDATE calls SET transcript = ? WHERE call_sid = ?", (json.dumps(transcript, ensure_ascii=False), call_sid))

    def finish_call(
        self,
        call_sid: str,
        *,
        outcome: str,
        summary: str = "",
        reservation_code: str = "",
    ) -> None:
        self._execute(
            "UPDATE calls SET ended_at = ?, outcome = ?, summary = ?, reservation_code = ? WHERE call_sid = ?",
            (_now(), outcome, summary, reservation_code, call_sid),
        )

    def get_call(self, call_sid: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM calls WHERE call_sid = ?", (call_sid,))
        if not rows:
            return None
        data = dict(rows[0])
        data["transcript"] = json.loads(data.get("transcript") or "[]")
        return data

    def recent_calls(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._query("SELECT call_sid, from_number, started_at, ended_at, outcome, summary FROM calls ORDER BY started_at DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def add_event(self, call_sid: str, kind: str, detail: str = "") -> None:
        self._execute(
            "INSERT INTO events (call_sid, kind, detail, created_at) VALUES (?, ?, ?, ?)",
            (call_sid, kind, detail, _now()),
        )

    def events(self, call_sid: str) -> list[dict[str, Any]]:
        rows = self._query("SELECT * FROM events WHERE call_sid = ? ORDER BY id", (call_sid,))
        return [dict(r) for r in rows]
