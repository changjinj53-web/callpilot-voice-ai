"""The agent's toolbox.

Every capability the voice agent can use is declared once, with a JSON schema
the LLM sees and a Python handler that runs it. The same handlers are called by
the no-API-key simulator, so a local demo exercises the exact production path.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable

import httpx

from .availability import (
    available_slots,
    is_valid_date,
    nearest_offered_time,
    slot_time_to_minutes,
    tables_needed,
    time_slots,
)
from .config import Settings
from .store import Store

log = logging.getLogger(__name__)

FAQ: dict[str, str] = {
    "hours": "We serve dinner every day from 5 pm to 10 pm, with the last seating at 9:30.",
    "location": "We're at 42 Dosan-daero, Gangnam-gu, Seoul — a three minute walk from Apgujeong Station exit 2.",
    "parking": "There's valet parking at the building entrance, 5,000 won, and street parking after 7 pm.",
    "menu": "We're a Korean charcoal barbecue house: Hanwoo short rib, marinated galbi, pork belly, and a vegetarian set with grilled mushrooms and tofu.",
    "price": "Dinner runs about 60,000 to 90,000 won per person, and the tasting set is 95,000 won.",
    "dress": "No dress code — come as you are.",
    "private": "We have two private rooms that seat six and ten; there's a 200,000 won minimum for the larger one.",
    "large party": "For parties of nine or more I'll take your details and the manager will call you back to arrange the room.",
    "allergy": "The kitchen handles nuts, shellfish, gluten and sesame; tell me what to avoid and I'll put it on the reservation.",
    "children": "Children are welcome, and we have high chairs and a kids' set menu.",
    "cancellation": "You can cancel free of charge up to 24 hours before, just give us the confirmation code.",
}


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


def normalise_phone(raw: str) -> str:
    digits = re.sub(r"[^\d+]", "", raw or "")
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if digits.startswith("0") and not digits.startswith("+"):
        digits = "+82" + digits[1:]
    return digits


@dataclass
class ToolContext:
    """Per-call state shared by every tool."""

    store: Store
    settings: Settings
    call_sid: str = "local-simulator"
    caller_number: str = ""
    collected: dict[str, Any] = field(default_factory=dict)
    reservation_code: str = ""
    handoff_requested: bool = False
    handoff_reason: str = ""
    ended: bool = False
    end_summary: str = ""
    sms_sent: list[dict[str, str]] = field(default_factory=list)

    @property
    def today(self) -> str:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo(self.settings.timezone)).strftime("%Y-%m-%d")


# --------------------------------------------------------------------------- SMS
class SmsSender:
    """Twilio REST SMS when credentials exist, otherwise a recorded dry run."""

    def __init__(self, settings: Settings, store: Store) -> None:
        self.settings = settings
        self.store = store

    async def send(self, to_number: str, body: str) -> dict[str, Any]:
        settings = self.settings
        if settings.twilio_account_sid and settings.twilio_auth_token and settings.twilio_phone_number:
            url = f"https://api.twilio.com/2010-04-01/Accounts/{settings.twilio_account_sid}/Messages.json"
            auth = (settings.twilio_account_sid, settings.twilio_auth_token)
            data = {"To": to_number, "From": settings.twilio_phone_number, "Body": body}
            try:
                async with httpx.AsyncClient(timeout=10) as client:
                    response = await client.post(url, data=data, auth=auth)
                payload = response.json()
                if response.status_code >= 400:
                    raise RuntimeError(payload.get("message", response.text))
                sid = payload.get("sid", "")
                self.store.add_outbox(to_number, body, status="sent", provider_sid=sid)
                return {"delivered": True, "sid": sid}
            except Exception as exc:  # pragma: no cover - network path
                log.warning("Twilio SMS failed: %s", exc)
                self.store.add_outbox(to_number, body, status="failed", error=str(exc)[:500])
                return {"delivered": False, "error": str(exc)}
        self.store.add_outbox(to_number, body, status="dry_run")
        return {"delivered": True, "dry_run": True}


# ---------------------------------------------------------------------- schemas
TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "check_availability",
        "description": "Look up free table times for a date. Use before promising any time.",
        "parameters": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "Date in YYYY-MM-DD"},
                "party_size": {"type": "integer", "description": "Number of guests"},
                "preferred_time": {"type": "string", "description": "24h HH:MM the caller asked for, if any"},
            },
            "required": ["date", "party_size"],
        },
    },
    {
        "name": "book_reservation",
        "description": "Create a confirmed reservation. Only call after the caller agreed to a specific time.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "phone": {"type": "string"},
                "date": {"type": "string", "description": "YYYY-MM-DD"},
                "time": {"type": "string", "description": "24h HH:MM"},
                "party_size": {"type": "integer"},
                "notes": {"type": "string", "description": "Allergies, occasion, seating preference"},
            },
            "required": ["name", "phone", "date", "time", "party_size"],
        },
    },
    {
        "name": "find_reservation",
        "description": "Look up an existing reservation by confirmation code or by phone number.",
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "phone": {"type": "string"},
                "date": {"type": "string", "description": "YYYY-MM-DD, optional"},
            },
        },
    },
    {
        "name": "cancel_reservation",
        "description": "Cancel a reservation with its confirmation code.",
        "parameters": {
            "type": "object",
            "properties": {"code": {"type": "string"}},
            "required": ["code"],
        },
    },
    {
        "name": "send_sms",
        "description": "Text the caller a confirmation or directions. Only the calling number can be texted.",
        "parameters": {
            "type": "object",
            "properties": {
                "body": {"type": "string"},
                "to": {"type": "string", "description": "Optional; defaults to the caller's number"},
            },
            "required": ["body"],
        },
    },
    {
        "name": "lookup_faq",
        "description": "Answer a question about hours, location, parking, menu, prices, private rooms, allergies, children, or cancellation.",
        "parameters": {
            "type": "object",
            "properties": {"topic": {"type": "string"}},
            "required": ["topic"],
        },
    },
    {
        "name": "escalate_to_human",
        "description": "Hand the call to the manager when the caller asks for a person or the request is outside policy.",
        "parameters": {
            "type": "object",
            "properties": {
                "reason": {"type": "string"},
                "caller_message": {"type": "string"},
            },
            "required": ["reason"],
        },
    },
    {
        "name": "end_call",
        "description": "Wrap up: record a one-paragraph summary of the call and what was agreed.",
        "parameters": {
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "outcome": {"type": "string", "enum": ["booked", "info_only", "cancelled", "escalated", "no_action"]},
            },
            "required": ["summary"],
        },
    },
]


# --------------------------------------------------------------------- handlers
async def _check_availability(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    settings = ctx.settings
    on_date = str(args.get("date") or "").strip()
    party = int(args.get("party_size") or 2)
    if not is_valid_date(settings, on_date):
        return {
            "ok": False,
            "error": "invalid_date",
            "message": f"'{on_date}' is not a bookable date. Today is {ctx.today}; bookings open 120 days ahead.",
            "today": ctx.today,
        }
    if party < 1 or party > settings.max_party:
        return {"ok": False, "error": "party_too_large", "message": f"We take parties of 1 to {settings.max_party} online."}
    offered = time_slots(settings)
    if not offered:
        return {"ok": False, "error": "closed", "message": "We have no seatings configured for that day."}
    preferred = args.get("preferred_time")
    snap = nearest_offered_time(settings, str(preferred)) if preferred else None
    slots = available_slots(ctx.store, settings, on_date, party, around=str(preferred) if preferred else None, limit=4)
    return {
        "ok": True,
        "date": on_date,
        "party_size": party,
        "requested_time": snap,
        "requested_time_available": bool(snap and any(s.time == snap for s in slots)),
        "alternatives": [s.time for s in slots],
        "service_hours": f"{offered[0]}-{offered[-1]}",
        "tables_needed": tables_needed(party, settings),
    }


async def _book(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    settings = ctx.settings
    name = str(args.get("name") or "").strip()
    phone = normalise_phone(str(args.get("phone") or ctx.caller_number))
    on_date = str(args.get("date") or "").strip()
    when = nearest_offered_time(settings, str(args.get("time") or ""))
    party = int(args.get("party_size") or 0)
    notes = str(args.get("notes") or "").strip()

    if not name or len(name) < 2:
        return {"ok": False, "error": "missing_name", "message": "I need the name for the reservation."}
    if len(re.sub(r"\D", "", phone)) < 8:
        return {"ok": False, "error": "invalid_phone", "message": "That phone number looks incomplete."}
    if not is_valid_date(settings, on_date):
        return {"ok": False, "error": "invalid_date", "message": f"I can only book between today ({ctx.today}) and 120 days ahead."}
    if when is None:
        return {"ok": False, "error": "invalid_time", "message": "I couldn't read that time; we seat from 5 pm to 9:30 pm."}
    if party < 1 or party > settings.max_party:
        return {"ok": False, "error": "party_too_large", "message": f"Online bookings cover 1 to {settings.max_party} guests."}

    slots = available_slots(ctx.store, settings, on_date, party, around=when, limit=len(time_slots(settings)))
    if not any(s.time == when for s in slots):
        return {
            "ok": False,
            "error": "slot_taken",
            "message": f"{when} just filled up.",
            "alternatives": [s.time for s in slots[:4]],
        }

    reservation = ctx.store.create_reservation(
        name=name,
        phone=phone,
        date=on_date,
        time=when,
        party_size=party,
        notes=notes,
        call_sid=ctx.call_sid,
    )
    ctx.reservation_code = reservation.code
    ctx.collected.update({"name": name, "phone": phone, "date": on_date, "time": when, "party_size": party, "notes": notes})
    ctx.store.add_event(ctx.call_sid, "reservation_created", f"{reservation.code} {on_date} {when} x{party}")

    sms: dict[str, Any] = {"delivered": False, "skipped": True}
    if settings.sms_confirmation:
        starts_at = datetime.strptime(f"{on_date} {when}", "%Y-%m-%d %H:%M")
        when_label = f"{starts_at:%a %b} {starts_at.day}, {clock_label(starts_at)}"
        body = (
            f"{settings.business_name}: table for {party} on {when_label} under {name}. "
            f"Confirmation {reservation.code}. Reply to this number to change or cancel."
        )
        sms = await SmsSender(settings, ctx.store).send(phone, body)
        if sms.get("delivered"):
            ctx.sms_sent.append({"to": phone, "body": body})

    return {
        "ok": True,
        "confirmation_code": reservation.code,
        "date": on_date,
        "time": when,
        "party_size": party,
        "name": name,
        "phone_last4": phone[-4:],
        "sms": "sent" if sms.get("delivered") and not sms.get("dry_run") else ("queued_demo" if sms.get("delivered") else "failed"),
        "notes": notes,
    }


async def _find(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    code = str(args.get("code") or "").strip().upper()
    phone = normalise_phone(str(args.get("phone") or "")) if args.get("phone") else ""
    found = ctx.store.find_reservation(code=code or None, phone=phone or None, date=str(args.get("date") or "") or None)
    if not found:
        return {"ok": False, "error": "not_found", "message": "I couldn't find a reservation with those details."}
    return {"ok": True, "reservation": found.as_dict()}


async def _cancel(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    code = str(args.get("code") or "").strip().upper()
    found = ctx.store.find_reservation(code=code)
    if not found:
        return {"ok": False, "error": "not_found", "message": "No reservation with that code."}
    ctx.store.cancel_reservation(found.code)
    ctx.store.add_event(ctx.call_sid, "reservation_cancelled", found.code)
    return {"ok": True, "cancelled": found.code, "date": found.date, "time": found.time}


async def _sms(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    body = str(args.get("body") or "").strip()
    target = normalise_phone(str(args.get("to") or ctx.caller_number))
    if not body:
        return {"ok": False, "error": "empty_body", "message": "There's nothing to send."}
    if not ctx.caller_number:
        ctx.caller_number = target
    if target != ctx.caller_number:
        # Guardrail: the agent may only text the person on the line.
        return {"ok": False, "error": "not_allowed", "message": "I can only text the number you're calling from."}
    result = await SmsSender(ctx.settings, ctx.store).send(target, body)
    if result.get("delivered"):
        ctx.sms_sent.append({"to": target, "body": body})
    return {"ok": bool(result.get("delivered")), **result, "to_last4": target[-4:]}


async def _faq(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    topic = str(args.get("topic") or "").strip().lower()
    aliases = {
        "opening": "hours", "open": "hours", "closing": "hours", "when": "hours", "time": "hours",
        "address": "location", "where": "location", "directions": "location", "how to get": "location",
        "valet": "parking", "car": "parking",
        "food": "menu", "dish": "menu", "dishes": "menu", "vegetarian": "menu", "vegan": "menu",
        "cost": "price", "prices": "price", "how much": "price", "budget": "price",
        "attire": "dress", "dress code": "dress",
        "room": "private", "private room": "private",
        "group": "large party", "large group": "large party", "party": "large party",
        "allergies": "allergy", "nuts": "allergy", "gluten": "allergy",
        "kids": "children", "child": "children", "family": "children",
        "cancel": "cancellation", "policy": "cancellation",
    }
    key = topic if topic in FAQ else aliases.get(topic)
    if key is None:
        hits = [k for k in FAQ if k in topic or topic in k]
        key = hits[0] if hits else None
    if key is None:
        return {"ok": False, "error": "unknown_topic", "known_topics": sorted(FAQ)}
    return {"ok": True, "topic": key, "answer": FAQ[key]}


async def _escalate(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    ctx.handoff_requested = True
    ctx.handoff_reason = str(args.get("reason") or "caller requested a person")
    ctx.store.add_event(ctx.call_sid, "escalation", ctx.handoff_reason)
    manager = ctx.settings.manager_phone
    return {
        "ok": True,
        "transferring": bool(manager),
        "message": (
            "Transferring the caller to the manager now."
            if manager
            else "The manager's line is unstaffed (demo mode), so take a message and promise a call back."
        ),
    }


async def _end(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    ctx.ended = True
    ctx.end_summary = str(args.get("summary") or "").strip()
    ctx.store.finish_call(
        ctx.call_sid,
        outcome=str(args.get("outcome") or "no_action"),
        summary=ctx.end_summary,
        reservation_code=ctx.reservation_code,
    )
    return {"ok": True, "logged": True}


HANDLERS: dict[str, Callable[[dict[str, Any], ToolContext], Awaitable[dict[str, Any]]]] = {
    "check_availability": _check_availability,
    "book_reservation": _book,
    "find_reservation": _find,
    "cancel_reservation": _cancel,
    "send_sms": _sms,
    "lookup_faq": _faq,
    "escalate_to_human": _escalate,
    "end_call": _end,
}


def tool_schemas() -> list[dict[str, Any]]:
    return TOOL_SCHEMAS


async def run_tool(name: str, args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    handler = HANDLERS.get(name)
    if handler is None:
        return {"ok": False, "error": "unknown_tool", "message": f"No tool named {name}."}
    if not isinstance(args, dict):
        return {"ok": False, "error": "bad_arguments", "message": "Arguments must be an object."}
    result = await handler(args, ctx)
    result.setdefault("ok", True)
    return result


def summarise_transcript(transcript: list[dict[str, Any]], ctx: ToolContext) -> str:
    """Deterministic fallback summary, used when the model did not call end_call."""
    caller_lines = [t["text"] for t in transcript if t.get("role") == "caller"][:3]
    parts: list[str] = []
    if ctx.reservation_code:
        when = f"{ctx.collected.get('date')}T{ctx.collected.get('time')}"
        parts.append(
            f"Booked {ctx.reservation_code} for {ctx.collected.get('party_size')} at {when} "
            f"under {ctx.collected.get('name')}."
        )
    if ctx.handoff_requested:
        parts.append(f"Escalated to a human: {ctx.handoff_reason}.")
    if not parts:
        parts.append("Caller had an inquiry; no reservation was created.")
    if caller_lines:
        parts.append("Caller said: " + " / ".join(caller_lines))
    return " ".join(parts)


def relative_date_from_text(text: str, today: str) -> str | None:
    """Small shared date parser (also used by the simulator brain)."""
    lowered = text.lower()
    base = datetime.strptime(today, "%Y-%m-%d")
    if "day after tomorrow" in lowered:
        return (base + timedelta(days=2)).strftime("%Y-%m-%d")
    if "tomorrow" in lowered:
        return (base + timedelta(days=1)).strftime("%Y-%m-%d")
    if "today" in lowered or "tonight" in lowered:
        return today
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if match:
        return match.group(0)
    match = re.search(r"\b(\d{1,2})[/-](\d{1,2})\b", text)
    if match:
        month, day = int(match.group(1)), int(match.group(2))
        year = base.year
        if (month, day) < (base.month, base.day):
            year += 1
        try:
            return datetime(year, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return None
    for fmt, pattern in (("%B %d", r"\b([A-Za-z]+ \d{1,2})\b"), ("%b %d", r"\b([A-Za-z]{3} \d{1,2})\b")):
        for match in re.finditer(pattern, text):
            try:
                parsed = datetime.strptime(f"{match.group(1)} {base.year}", f"{fmt} %Y")
            except ValueError:
                continue
            if parsed.date() < base.date():
                parsed = parsed.replace(year=base.year + 1)
            return parsed.strftime("%Y-%m-%d")
    weekday_match = re.search(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", lowered)
    if weekday_match:
        names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        target = names.index(weekday_match.group(1))
        delta = (target - base.weekday()) % 7 or 7
        return (base + timedelta(days=delta)).strftime("%Y-%m-%d")
    return None


def clock_label(moment: datetime) -> str:
    """'6:30 PM' — portable across platforms (no %-I)."""
    suffix = "AM" if moment.hour < 12 else "PM"
    display = moment.hour % 12 or 12
    return f"{display}:{moment.minute:02d} {suffix}"


def pretty_time(hhmm: str) -> str:
    minutes = slot_time_to_minutes(hhmm)
    if minutes is None:
        return hhmm
    hour, minute = divmod(minutes, 60)
    suffix = "AM" if hour < 12 else "PM"
    display = hour % 12 or 12
    if minute == 0:
        return f"{display} {suffix}"
    return f"{display}:{minute:02d} {suffix}"
