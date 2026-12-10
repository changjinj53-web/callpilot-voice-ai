"""Deterministic, no-API-key receptionist brain.

It is a small slot-filling dialogue manager: parse intent and slots from the
utterance, call the same tools the LLM brain calls, and answer. This is what
runs when ``LLM_PROVIDER=simulator``, so judges (and the test suite) can exercise
the whole system without credentials.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import AsyncIterator

from ..availability import available_slots, nearest_offered_time, time_slots
from ..conversation import ConversationState
from ..tools import pretty_time, relative_date_from_text, run_tool
from .base import chunk_text

WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "a couple": 2, "couple": 2, "a few": 3,
}
YES = re.compile(r"\b(yes|yeah|yep|yup|sure|ok|okay|sounds good|that works|works for me|please do|perfect|correct|right|confirm|confirmed|do it|book it|go ahead)\b|네|예|좋아요|그래요|맞아요", re.I)
NO = re.compile(r"\b(no|nope|nah|not really|that doesn't work|don't|do not|another|cancel that)\b|아니요|싫어요", re.I)
HUMAN = re.compile(r"\b(human|real person|manager|owner|staff|someone|speak to a person|talk to a person|representative)\b|사람|매니저|직원", re.I)
BYE = re.compile(r"\b(bye|goodbye|that's all|that is all|nothing else|thanks? (a lot|so much)?,? bye|have a good)\b|수고|안녕히", re.I)
GREETING = re.compile(r"^(hi|hello|hey|good (morning|afternoon|evening)|여보세요|안녕하세요)\b", re.I)
THANKS = re.compile(r"\b(thanks|thank you|appreciate it|고마워|감사)\b", re.I)
BOOK = re.compile(r"\b(book|booking|reserve|reservation|table for|a table|seat us|party of|자리|예약)\b", re.I)
CANCEL = re.compile(r"\b(cancel|cancellation|call off|drop (?:the|my) reservation)\b|취소", re.I)
LOOKUP = re.compile(
    r"\b(check|confirm|look up|find)\s+(?:my|the|our)\s+(?:reservation|booking|table)\b"
    r"|\bdo i have a (?:reservation|booking|table)\b"
    r"|\bwhat time is my (?:table|reservation|booking)\b"
    r"|내 예약",
    re.I,
)

FAQ_KEYWORDS: dict[str, list[str]] = {
    "parking": ["parking", "park", "valet", "주차"],
    "hours": ["hours", "open", "close", "closing", "what time do you", "how late", "영업"],
    "location": ["where", "address", "located", "direction", "subway", "station", "위치", "주소"],
    "menu": ["menu", "what do you serve", "food", "dish", "vegetarian", "vegan", "메뉴"],
    "price": ["price", "cost", "how much", "expensive", "set menu", "가격"],
    "private": ["private room", "private dining", "room for", "단체"],
    "allergy": ["allergy", "allergic", "gluten", "nut", "shellfish", "알레르기"],
    "children": ["kid", "child", "children", "high chair", "아이"],
    "large party": ["large party", "large group", "nine people", "ten people", "big group"],
    "dress": ["dress code", "what should i wear", "attire"],
    "cancellation": ["cancellation policy", "cancel policy", "how late can i cancel"],
}


def _word_numbers(text: str) -> int | None:
    for word, value in sorted(WORD_NUMBERS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(word)}\b", text, re.I):
            return value
    return None


def extract_party_size(text: str) -> int | None:
    match = re.search(r"\b(?:party of|table for|for|seats? for|reservation for)\s+(\d{1,2})\b", text, re.I)
    if match:
        return int(match.group(1))
    match = re.search(r"\b(\d{1,2})\s*(?:people|persons|guests|of us|adults)\b", text, re.I)
    if match:
        return int(match.group(1))
    match = re.search(r"(\d{1,2})\s*명", text)
    if match:
        return int(match.group(1))
    if re.search(r"\b(just me|for myself|solo)\b", text, re.I):
        return 1
    for pattern in (r"\b(?:party of|table for|for)\s+([a-z ]{3,12})\b",):
        match = re.search(pattern, text, re.I)
        if match:
            value = _word_numbers(match.group(1))
            if value:
                return value
    if re.search(r"\b(a couple|couple of us)\b", text, re.I):
        return 2
    return None


def extract_time(text: str) -> str | None:
    lowered = text.lower()
    match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b", lowered)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2) or 0)
        if match.group(3).startswith("p") and hour < 12:
            hour += 12
        if match.group(3).startswith("a") and hour == 12:
            hour = 0
        return f"{hour:02d}:{minute:02d}"
    match = re.search(r"\b(\d{1,2}):(\d{2})\b", lowered)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
        if 1 <= hour <= 11:
            hour += 12  # dinner service
        return f"{hour:02d}:{minute:02d}"
    match = re.search(r"\b(\d{1,2})\s*(?:o'clock|oclock|시)\b", lowered)
    if match:
        hour = int(match.group(1))
        if 1 <= hour <= 11:
            hour += 12
        return f"{hour:02d}:00"
    for word, value in (("five", 17), ("six", 18), ("seven", 19), ("eight", 20), ("nine", 21), ("ten", 22)):
        if re.search(rf"\b{word}\s*(?:o'clock|pm|p\.m\.)\b", lowered):
            return f"{value:02d}:00"
    match = re.search(r"\b(?:at|around|by|after|before)\s+(five|six|seven|eight|nine|ten)\b", lowered)
    if match:
        return f"{dict(five=17, six=18, seven=19, eight=20, nine=21, ten=22)[match.group(1)]:02d}:00"
    if re.search(r"\b(half past|thirty)\b", lowered) and re.search(r"\bsix\b", lowered):
        return "18:30"
    return None


def extract_name(text: str) -> str | None:
    patterns = [
        r"\bmy name is ([A-Za-z][A-Za-z'\- ]{1,40})",
        r"\bthis is ([A-Za-z][A-Za-z'\- ]{1,40})",
        r"\bit'?s ([A-Za-z][A-Za-z'\- ]{1,40})",
        r"\bunder ([A-Za-z][A-Za-z'\- ]{1,40})",
        r"\bname'?s ([A-Za-z][A-Za-z'\- ]{1,40})",
        r"\b([가-힣]{2,5})\s*(?:입니다|이에요|예요|라고)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            name = match.group(1).strip(" .,!")
            name = re.sub(r"\s+(please|thanks|thank you)$", "", name, flags=re.I)
            if name:
                return name.title() if name.isascii() else name
    return None


def extract_phone(text: str) -> str | None:
    match = re.search(r"(\+?\d[\d\s\-()]{7,}\d)", text)
    if not match:
        return None
    digits = re.sub(r"[^\d+]", "", match.group(1))
    return digits if len(re.sub(r"\D", "", digits)) >= 8 else None


def extract_code(text: str) -> str | None:
    match = re.search(r"\b([A-Za-z]{2})[\s-]?([A-Za-z0-9]{4})\b", text)
    if match and match.group(1).upper() == "CP":
        return f"CP-{match.group(2).upper()}"
    match = re.search(r"\bCP-?[A-Za-z0-9]{4}\b", text, re.I)
    return match.group(0).upper().replace("CP", "CP-").replace("--", "-") if match else None


def spoken_code(code: str) -> str:
    return " ".join("dash" if ch == "-" else ch.upper() for ch in code)


def pretty_date(value: str) -> str:
    parsed = datetime.strptime(value, "%Y-%m-%d")
    return f"{parsed:%A, %B} {parsed.day}"


class SimulatorBrain:
    """Rule-based receptionist used for offline runs and tests."""

    name = "simulator"
    provider = "simulator"

    def __init__(self, fallback_reason: str = "") -> None:
        self.fallback_reason = fallback_reason

    # ------------------------------------------------------------------ public
    async def respond(self, state: ConversationState, utterance: str) -> AsyncIterator[str]:
        utterance = (utterance or "").strip()
        if utterance:
            state.add_caller(utterance)
        try:
            reply = await self._reply(state, utterance)
        except Exception as exc:  # never leave the caller in silence
            reply = "Sorry, I had trouble with that. Could you say it once more?"
            state.note("error", f"simulator: {exc!r}")
        if reply:
            state.add_agent(reply)
        for chunk in chunk_text(reply or ""):
            yield chunk

    # ------------------------------------------------------------------ dialog
    async def _reply(self, state: ConversationState, text: str) -> str:
        ctx = state.ctx
        stage = ctx.collected.get("stage")
        lowered = text.lower()

        if not text:
            return "I'm sorry, I didn't catch that. How can I help?"

        if HUMAN.search(text):
            return await self._escalate(state, text)
        if BYE.search(text):
            return await self._end(state, text)

        faq_topic = self._detect_faq(lowered)
        if stage in {"ask_name", "ask_phone"} and faq_topic and not extract_name(text):
            return await self._faq(state, faq_topic)
        if stage:
            handled, reply = await self._continue_stage(state, text, stage)
            if handled:
                return reply

        if CANCEL.search(text) and faq_topic != "cancellation":
            return await self._start_cancel(state, text)
        if LOOKUP.search(text):
            return await self._lookup(state, text)
        if faq_topic:
            return await self._faq(state, faq_topic)
        if BOOK.search(text) or extract_party_size(text) or extract_time(text) or relative_date_from_text(text, ctx.today):
            return await self._start_booking(state, text)
        if THANKS.search(text) and not BOOK.search(text):
            return "You're very welcome. Is there anything else I can help with?"
        if GREETING.search(lowered):
            return (
                f"Hi, and welcome to {ctx.settings.business_name}. I can book a table or answer questions "
                "about the menu, hours or parking. What can I do for you?"
            )
        return (
            "I can book a table, check or cancel a reservation, or answer questions about the restaurant. "
            "Which would you like?"
        )

    # --------------------------------------------------------------- booking
    async def _start_booking(self, state: ConversationState, text: str) -> str:
        ctx = state.ctx
        ctx.collected.setdefault("intent", "book")
        party = extract_party_size(text)
        when_date = relative_date_from_text(text, ctx.today)
        when_time = extract_time(text)
        if party:
            ctx.collected["party_size"] = party
        if when_date:
            ctx.collected["date"] = when_date
        if when_time:
            ctx.collected["time"] = when_time

        if not ctx.collected.get("party_size"):
            ctx.collected["stage"] = "ask_party"
            return "Happy to help with a reservation. How many guests will be joining?"
        if not ctx.collected.get("date"):
            ctx.collected["stage"] = "ask_date"
            return "For which day would you like the table? We're open every evening."
        if not ctx.collected.get("time"):
            return await self._offer_slots(state, preference=None)
        return await self._offer_slots(state, preference=ctx.collected["time"])

    async def _offer_slots(self, state: ConversationState, preference: str | None) -> str:
        ctx = state.ctx
        settings = ctx.settings
        on_date = ctx.collected["date"]
        party = int(ctx.collected["party_size"])
        result = await run_tool(
            "check_availability",
            {"date": on_date, "party_size": party, "preferred_time": preference},
            ctx,
        )
        if not result.get("ok"):
            return result.get("message", "That date doesn't work for us, I'm afraid.")

        options: list[str] = result.get("alternatives", [])
        snapped = result.get("requested_time")
        ctx.collected["alternatives"] = options

        if not options:
            ctx.collected["stage"] = "ask_date"
            return f"That evening is fully booked for {party}. Would another day work for you?"

        if preference and result.get("requested_time_available") and snapped:
            ctx.collected["time"] = snapped
            ctx.collected["stage"] = "confirm_slot"
            return (
                f"I can seat {party} on {pretty_date(on_date)} at {pretty_time(snapped)}. "
                "Shall I book that?"
            )

        ctx.collected["stage"] = "pick_time"
        spoken = [pretty_time(t) for t in options[:3]]
        listing = spoken[0] if len(spoken) == 1 else ", ".join(spoken[:-1]) + " or " + spoken[-1]
        if preference and snapped:
            return f"{pretty_time(snapped)} is taken that evening. I have {listing} open. Which works best?"
        return f"On {pretty_date(on_date)} I have {listing} open. Which works best?"

    async def _continue_stage(self, state: ConversationState, text: str, stage: str) -> tuple[bool, str]:
        ctx = state.ctx
        lowered = text.lower()

        if stage == "ask_party":
            value = extract_party_size(text) or _word_numbers(text)
            if isinstance(text.strip(), str) and text.strip().isdigit():
                value = int(text.strip())
            if not value:
                return True, "Just so I get the table right — how many guests?"
            ctx.collected["party_size"] = value
            return True, await self._start_booking_after_slot(state)

        if stage == "ask_date":
            when_date = relative_date_from_text(text, ctx.today)
            if not when_date:
                return True, "Which date did you have in mind? You can say something like 'tomorrow' or 'Friday'."
            ctx.collected["date"] = when_date
            return True, await self._start_booking_after_slot(state)

        if stage in {"pick_time", "ask_time"}:
            when_time = extract_time(text)
            if when_time is None:
                options = ctx.collected.get("alternatives") or [s.time for s in available_slots(ctx.store, ctx.settings, ctx.collected.get("date", ctx.today), int(ctx.collected.get("party_size", 2)), limit=3)]
                spoken = ", ".join(pretty_time(t) for t in options[:3])
                return True, f"I didn't catch a time. I have {spoken}. Which would you like?"
            return True, await self._offer_slots(state, preference=when_time)

        if stage == "confirm_slot":
            if YES.search(text):
                if not ctx.collected.get("name"):
                    ctx.collected["stage"] = "ask_name"
                    return True, "Great. What name should I put on the reservation?"
                return True, await self._ask_for_phone(state)
            if NO.search(text):
                return True, await self._offer_slots(state, preference=None)
            when_time = extract_time(text)
            if when_time:
                return True, await self._offer_slots(state, preference=when_time)
            when_date = relative_date_from_text(text, ctx.today)
            party = extract_party_size(text)
            if when_date or party:
                if when_date:
                    ctx.collected["date"] = when_date
                if party:
                    ctx.collected["party_size"] = party
                return True, await self._offer_slots(state, preference=ctx.collected.get("time"))
            return True, "Just to confirm: shall I book that table? Yes or no works."

        if stage == "ask_name":
            name = extract_name(text)
            if not name:
                cleaned = re.sub(r"^(it'?s|this is|my name is|the name'?s)\s+", "", text.strip(), flags=re.I)
                cleaned = re.sub(r"[^A-Za-z가-힣'\- ]", "", cleaned).strip()
                if cleaned and len(cleaned) <= 40:
                    name = cleaned.title() if cleaned.isascii() else cleaned
            if not name:
                return True, "Sorry, what name should the reservation be under?"
            ctx.collected["name"] = name
            return True, await self._ask_for_phone(state)

        if stage == "ask_phone":
            phone = extract_phone(text)
            if not phone:
                return True, "Could you give me the best number for the confirmation text?"
            ctx.collected["phone"] = phone
            return True, await self._finish_booking(state)

        if stage == "confirm_phone":
            if YES.search(text):
                return True, await self._finish_booking(state)
            phone = extract_phone(text)
            if phone:
                ctx.collected["phone"] = phone
                return True, await self._finish_booking(state)
            if NO.search(text):
                ctx.collected["stage"] = "ask_phone"
                return True, "No problem — what number should I text instead?"
            return True, "Should I text the confirmation to the number you're calling from?"

        if stage == "ask_code":
            code = extract_code(text)
            if not code:
                return True, "The code is four letters and numbers after C P, on your confirmation text."
            ctx.collected["code"] = code
            return True, await self._confirm_cancel(state, code)

        if stage == "confirm_cancel":
            if YES.search(text):
                code = ctx.collected.get("code", "")
                result = await run_tool("cancel_reservation", {"code": code}, ctx)
                ctx.collected["stage"] = None
                if result.get("ok"):
                    ctx.collected["intent"] = None
                    return True, f"Done — {code} is cancelled. Sorry we won't see you this time."
                return True, "I couldn't cancel that one. Let me put you through to the manager."
            if NO.search(text):
                ctx.collected["stage"] = None
                return True, "All right, I've left the reservation as it is. Anything else?"
            return True, "Shall I cancel that reservation? Yes or no."

        return False, ""

    async def _start_booking_after_slot(self, state: ConversationState) -> str:
        ctx = state.ctx
        if not ctx.collected.get("date"):
            ctx.collected["stage"] = "ask_date"
            return "And which day would you like?"
        if not ctx.collected.get("time"):
            return await self._offer_slots(state, preference=None)
        return await self._offer_slots(state, preference=ctx.collected.get("time"))

    async def _ask_for_phone(self, state: ConversationState) -> str:
        ctx = state.ctx
        caller = ctx.caller_number
        if caller:
            ctx.collected["phone"] = caller
            ctx.collected["stage"] = "confirm_phone"
            return (
                f"I'll send the confirmation to the number you're calling from, ending {caller[-4:]}. "
                "Is that the best number?"
            )
        ctx.collected["stage"] = "ask_phone"
        return "And what's the best mobile number for the confirmation text?"

    async def _finish_booking(self, state: ConversationState) -> str:
        ctx = state.ctx
        args = {
            "name": ctx.collected.get("name", ""),
            "phone": ctx.collected.get("phone") or ctx.caller_number,
            "date": ctx.collected.get("date", ""),
            "time": ctx.collected.get("time", ""),
            "party_size": int(ctx.collected.get("party_size") or 2),
            "notes": ctx.collected.get("notes", ""),
        }
        result = await run_tool("book_reservation", args, ctx)
        ctx.collected["stage"] = None
        if not result.get("ok"):
            if result.get("error") == "slot_taken":
                ctx.collected["alternatives"] = result.get("alternatives", [])
                ctx.collected["stage"] = "pick_time"
                options = ", ".join(pretty_time(t) for t in result.get("alternatives", [])[:3])
                return f"That time just filled up. I still have {options}. Which would you like?"
            return result.get("message", "I couldn't complete that booking.")
        code = result["confirmation_code"]
        party = result["party_size"]
        sms_line = (
            "I've texted the confirmation to you."
            if result.get("sms") == "sent"
            else "I have it here, and the confirmation text will follow."
        )
        return (
            f"You're all set: a table for {party} on {pretty_date(result['date'])} at "
            f"{pretty_time(result['time'])}, under {result['name']}. "
            f"Your confirmation code is {spoken_code(code)}. {sms_line} Anything else I can do?"
        )

    # ---------------------------------------------------------------- lookup
    async def _lookup(self, state: ConversationState, text: str) -> str:
        ctx = state.ctx
        code = extract_code(text)
        args: dict[str, str] = {"code": code} if code else {"phone": ctx.caller_number}
        result = await run_tool("find_reservation", args, ctx)
        if not result.get("ok"):
            return (
                "I don't see a reservation on this number. Would you like me to make one? "
                "If you booked under another number, I can look it up with the confirmation code."
            )
        found = result["reservation"]
        return (
            f"I have a table for {found['party_size']} on {pretty_date(found['date'])} at "
            f"{pretty_time(found['time'])} under {found['name']}. "
            f"The confirmation code is {spoken_code(found['code'])}. Shall I change or cancel it?"
        )

    # ------------------------------------------------------------ cancelling
    async def _start_cancel(self, state: ConversationState, text: str) -> str:
        ctx = state.ctx
        ctx.collected["intent"] = "cancel"
        code = extract_code(text)
        if not code:
            found = ctx.store.find_reservation(phone=ctx.caller_number) if ctx.caller_number else None
            if found:
                code = found.code
        if not code:
            ctx.collected["stage"] = "ask_code"
            return "I can cancel that. What's the confirmation code from your text?"
        ctx.collected["code"] = code
        found = ctx.store.find_reservation(code=code)
        if not found:
            ctx.collected["stage"] = "ask_code"
            return "I couldn't find that code. Could you read it once more?"
        return await self._confirm_cancel(state, code, prompt_only=True)

    async def _confirm_cancel(self, state: ConversationState, code: str, prompt_only: bool = False) -> str:
        ctx = state.ctx
        found = ctx.store.find_reservation(code=code)
        if not found:
            ctx.collected["stage"] = "ask_code"
            return "I couldn't find that code. Could you read it once more?"
        if prompt_only:
            ctx.collected["stage"] = "confirm_cancel"
            return (
                f"I have {code}: a table for {found.party_size} on {pretty_date(found.date)} at "
                f"{pretty_time(found.time)} under {found.name}. Shall I cancel it?"
            )
        result = await run_tool("cancel_reservation", {"code": code}, ctx)
        ctx.collected["stage"] = None
        if result.get("ok"):
            return f"Cancelled — {code} is no longer on the book. Anything else?"
        return "That cancellation didn't go through. I'll get the manager involved."

    # ----------------------------------------------------------------- other
    async def _faq(self, state: ConversationState, topic: str) -> str:
        result = await run_tool("lookup_faq", {"topic": topic}, state.ctx)
        if not result.get("ok"):
            return "I'm not sure about that one, but I can take your number and have someone call you back."
        return str(result["answer"])

    def _detect_faq(self, lowered: str) -> str | None:
        best: tuple[int, str] | None = None
        for topic, words in FAQ_KEYWORDS.items():
            for word in words:
                if word in lowered:
                    score = len(word)
                    if best is None or score > best[0]:
                        best = (score, topic)
        return best[1] if best else None

    async def _escalate(self, state: ConversationState, text: str) -> str:
        ctx = state.ctx
        result = await run_tool("escalate_to_human", {"reason": f"caller asked for a person: {text}"}, ctx)
        if result.get("transferring"):
            return "Of course — I'm connecting you to the manager now. One moment, please."
        return (
            "The manager is with another guest right now. I've flagged this call, and they'll ring you back "
            f"within fifteen minutes on the number you're calling from, ending {ctx.caller_number[-4:] or 'your line'}. "
            "Is there anything I can note down for them?"
        )

    async def _end(self, state: ConversationState, text: str) -> str:
        ctx = state.ctx
        result = await run_tool(
            "end_call",
            {"summary": state.summary(), "outcome": state.outcome()},
            ctx,
        )
        assert result.get("ok")
        business = ctx.settings.business_name
        return f"Thanks for calling {business}. Have a lovely evening!"
