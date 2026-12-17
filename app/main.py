"""FastAPI entrypoint: Twilio webhooks, the ConversationRelay socket, and a demo API."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from . import __version__
from .agent import Brain, SimulatorBrain, build_brain
from .availability import available_slots, is_valid_date, time_slots
from .config import Settings, cached_settings
from .relay import RelaySession
from .security import valid_signature
from .store import Store
from .twiml import build_connect_twiml, build_error_twiml, build_handoff_twiml


SHOWCASE_PATH = Path(__file__).resolve().parent / "static" / "showcase.html"


def create_app(
    *,
    settings: Settings | None = None,
    store: Store | None = None,
    brain: Brain | None = None,
) -> FastAPI:
    settings = settings or cached_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    store = store or Store(settings.database_path)
    brain = brain or build_brain(settings)

    app = FastAPI(
        title="CallPilot",
        version=__version__,
        description="Real-time voice AI receptionist on Twilio ConversationRelay",
    )
    app.state.settings = settings
    app.state.store = store
    app.state.brain = brain

    # ------------------------------------------------------------------ basics
    @app.get("/health")
    async def health() -> dict[str, Any]:
        today = datetime.now(ZoneInfo(settings.timezone)).strftime("%Y-%m-%d")
        return {
            "status": "ok",
            "version": __version__,
            "brain": getattr(brain, "name", "unknown"),
            "provider": getattr(brain, "provider_label", getattr(brain, "name", "unknown")),
            "business": settings.business_name,
            "reservations_today": len(store.reservations_on(today)),
            "relay_ready": bool(settings.public_base_url) or not settings.validate_signature,
        }

    # ------------------------------------------------------- Twilio webhooks
    def _verify(request: Request, params: dict[str, str]) -> None:
        if not settings.validate_signature:
            return
        if not settings.twilio_auth_token:
            # Dev mode: no auth token configured, so there is nothing to verify against.
            return
        url = (
            f"{settings.public_base_url}{request.url.path}"
            if settings.public_base_url
            else str(request.url)
        )
        signature = request.headers.get("x-twilio-signature")
        if not valid_signature(settings.twilio_auth_token, url, params, signature):
            raise HTTPException(status_code=403, detail="invalid Twilio signature")

    @app.post("/twilio/voice")
    async def incoming_call(request: Request) -> Response:
        form = dict((await request.form()).items())
        params = {key: str(value) for key, value in form.items()}
        _verify(request, params)
        store.add_event(params.get("CallSid", "unknown"), "incoming_webhook", f"from={params.get('From', '')}")
        # Prefer the configured public URL (it is what Twilio signed and what ngrok forwards);
        # otherwise derive it from the request so a fresh ngrok tunnel works with no config.
        base = settings.public_base_url or _base_from_request(request)
        xml = build_connect_twiml(settings, base_url=base)
        if not base:
            logging.getLogger(__name__).warning(
                "No public base URL: set PUBLIC_BASE_URL so ConversationRelay knows where to connect."
            )
        return Response(content=xml, media_type="application/xml")

    @app.post("/twilio/handoff")
    async def handoff(request: Request) -> Response:
        form = dict((await request.form()).items())
        params = {key: str(value) for key, value in form.items()}
        _verify(request, params)
        status = params.get("DialCallStatus", "") or params.get("CallStatus", "")
        return Response(content=build_handoff_twiml(settings, status=status), media_type="application/xml")

    @app.get("/twilio/voice")
    async def voice_probe(request: Request) -> Response:
        """Handy in a browser: see the TwiML without a live call."""
        base = settings.public_base_url or _base_from_request(request)
        return Response(content=build_connect_twiml(settings, base_url=base), media_type="application/xml")

    # ---------------------------------------------------------- relay socket
    @app.websocket("/ws")
    async def relay_socket(websocket: WebSocket) -> None:
        session = RelaySession(websocket, brain=brain, store=store, settings=settings)
        await session.run()

    # ------------------------------------------------------------ demo API
    @app.get("/api/availability")
    async def api_availability(date: str, party_size: int = 2) -> JSONResponse:
        if not is_valid_date(settings, date):
            raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD within the next 120 days")
        if not 1 <= party_size <= settings.max_party:
            raise HTTPException(status_code=400, detail=f"party_size must be 1..{settings.max_party}")
        slots = available_slots(store, settings, date, party_size, limit=len(time_slots(settings)))
        return JSONResponse(
            {
                "date": date,
                "party_size": party_size,
                "service_hours": [time_slots(settings)[0], time_slots(settings)[-1]],
                "available": [slot.as_dict() for slot in slots],
            }
        )

    @app.get("/api/reservations")
    async def api_reservations(date: str | None = None) -> dict[str, Any]:
        if date:
            try:
                datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD")
        reservations = store.reservations_on(date) if date else []
        return {"date": date, "count": len(reservations), "reservations": [r.as_dict() for r in reservations]}

    @app.get("/api/calls")
    async def api_calls(limit: int = 20) -> dict[str, Any]:
        return {"calls": store.recent_calls(limit=min(limit, 100))}

    @app.get("/api/calls/{call_sid}")
    async def api_call(call_sid: str) -> dict[str, Any]:
        record = store.get_call(call_sid)
        if record is None:
            raise HTTPException(status_code=404, detail="unknown call")
        record["events"] = store.events(call_sid)
        return record

    @app.get("/api/outbox")
    async def api_outbox(limit: int = 20) -> dict[str, Any]:
        return {"messages": store.outbox(limit=min(limit, 100))}

    # ------------------------------------------------------ visitor showcase
    @app.get("/")
    async def showcase() -> FileResponse:
        """Visitor-facing first screen: demo video, real call dialogue, tools."""
        return FileResponse(SHOWCASE_PATH, media_type="text/html; charset=utf-8")

    # -------------------------------------------------------------- dashboard
    @app.get("/admin", response_class=HTMLResponse)
    async def dashboard() -> str:
        today = datetime.now(ZoneInfo(settings.timezone)).strftime("%Y-%m-%d")
        reservations = store.reservations_on(today)
        calls = store.recent_calls(limit=10)
        messages = store.outbox(limit=5)
        rows = "".join(
            f"<tr><td>{r.time}</td><td>{r.party_size}</td><td>{_esc(r.name)}</td>"
            f"<td>{_esc(r.phone[-4:].rjust(4, '*'))}</td><td><code>{r.code}</code></td></tr>"
            for r in reservations
        ) or '<tr><td colspan="5" class="muted">No bookings yet today.</td></tr>'
        call_rows = "".join(
            f"<tr><td>{_esc(c['started_at'][11:16])}</td><td>{_esc(c['from_number'])}</td>"
            f"<td>{_esc(c['outcome'])}</td><td>{_esc((c['summary'] or '')[:110])}</td></tr>"
            for c in calls
        ) or '<tr><td colspan="4" class="muted">No calls yet. Dial the number, or run scripts/simulate_call.py.</td></tr>'
        sms_rows = "".join(
            f"<li><span class='tag'>{_esc(m['status'])}</span> {_esc(m['body'][:110])}</li>" for m in messages
        ) or "<li class='muted'>No texts yet.</li>"
        return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CallPilot · {_esc(settings.business_name)}</title>
<style>
 body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;margin:0;background:#0f1419;color:#e8edf2}}
 .wrap{{max-width:960px;margin:0 auto;padding:28px 20px 60px}}
 h1{{font-size:22px;margin:0 0 4px}} .sub{{color:#8b98a5;font-size:13px;margin-bottom:24px}}
 section{{background:#1a2028;border:1px solid #2d3748;border-radius:12px;padding:16px 18px;margin-bottom:16px}}
 h2{{font-size:14px;text-transform:uppercase;letter-spacing:.08em;color:#93c5fd;margin:0 0 12px}}
 table{{width:100%;border-collapse:collapse;font-size:13px}} td,th{{text-align:left;padding:6px 8px;border-bottom:1px solid #232b35}}
 th{{color:#8b98a5;font-weight:500;font-size:11px;text-transform:uppercase}}
 code{{background:#232b35;padding:2px 6px;border-radius:4px;font-size:12px}}
 ul{{list-style:none;padding:0;margin:0;font-size:13px}} li{{padding:6px 0;border-bottom:1px solid #232b35}}
 .tag{{background:#232b35;border-radius:4px;padding:1px 6px;font-size:11px;color:#93c5fd}}
 .muted{{color:#8b98a5}} footer{{color:#8b98a5;font-size:12px;margin-top:22px}}
</style></head><body><div class="wrap">
<h1>CallPilot · {_esc(settings.business_name)}</h1>
<div class="sub">Voice AI host on Twilio ConversationRelay · brain: <code>{_esc(str(getattr(brain, 'provider_label', getattr(brain, 'name', '?'))))}</code> · {today}</div>
<section><h2>Today's reservations</h2><table>
<tr><th>Time</th><th>Party</th><th>Name</th><th>Phone</th><th>Code</th></tr>{rows}</table></section>
<section><h2>Recent calls</h2><table>
<tr><th>Time (UTC)</th><th>From</th><th>Outcome</th><th>Summary</th></tr>{call_rows}</table></section>
<section><h2>Outbound texts</h2><ul>{sms_rows}</ul></section>
<footer><a href="/" style="color:#93c5fd">← CallPilot 소개 페이지</a> · API: <code>/health</code> · <code>/api/availability?date=YYYY-MM-DD</code> · <code>/api/calls</code> · <code>/twilio/voice</code> (TwiML)</footer>
</div></body></html>"""

    @app.get("/favicon.ico")
    async def favicon() -> Response:
        return Response(status_code=204)

    return app


def _esc(value: Any) -> str:
    from html import escape

    return escape(str(value), quote=True)


def _base_from_request(request: Request) -> str:
    """Public origin as the tunnel sees it (ngrok, Cloud Run, Fly...)."""
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "https"
    return f"{proto}://{host}".rstrip("/") if host else ""


app = create_app()
