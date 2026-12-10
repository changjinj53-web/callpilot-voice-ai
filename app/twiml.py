"""TwiML builders for the Twilio number."""

from __future__ import annotations

from xml.sax.saxutils import escape, quoteattr

from .config import Settings


def websocket_url(base_url: str) -> str:
    """Turn PUBLIC_BASE_URL into the wss:// URL ConversationRelay will dial."""
    base = (base_url or "").rstrip("/")
    if not base:
        return ""
    if base.startswith("https://"):
        return "wss://" + base[len("https://"):] + "/ws"
    if base.startswith("http://"):
        return "ws://" + base[len("http://"):] + "/ws"
    if base.startswith("wss://") or base.startswith("ws://"):
        return base + "/ws"
    return "wss://" + base + "/ws"


def build_connect_twiml(settings: Settings, *, base_url: str | None = None) -> str:
    """Incoming-call TwiML: hand the media stream to ConversationRelay."""
    base = (base_url if base_url is not None else settings.public_base_url).rstrip("/")
    ws_url = websocket_url(base)
    greeting = settings.welcome_greeting.format(business=settings.business_name)
    action = f"{base}/twilio/handoff" if base else "/twilio/handoff"

    if not ws_url:
        return build_error_twiml(
            "Sorry, our phone system is not fully configured. Please call back shortly."
        )
    relay_attributes = {
        "url": ws_url,
        "welcomeGreeting": greeting,
        "welcomeGreetingInterruptible": "speech",
        "ttsProvider": settings.tts_provider,
        "voice": settings.tts_voice,
        "language": settings.relay_language,
        "transcriptionProvider": "Deepgram",
        "speechModel": "nova-3-general",
        "interruptSensitive": "true",
        "dtmfDetection": "true",
    }
    rendered = " ".join(f"{name}={quoteattr(str(value))}" for name, value in relay_attributes.items())
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        f"  <Connect action={quoteattr(action)} method=\"POST\">\n"
        f"    <ConversationRelay {rendered}>\n"
        f"      <Parameter name=\"business\" value={quoteattr(settings.business_name)}/>\n"
        "      <Parameter name=\"flow\" value=\"reservations\"/>\n"
        "    </ConversationRelay>\n"
        "  </Connect>\n"
        "</Response>"
    )


def build_handoff_twiml(settings: Settings, *, status: str = "") -> str:
    """Twilio calls this after ConversationRelay ends with handoff=true."""
    if status == "completed" and not settings.manager_phone:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f"<Response><Say>{escape('Thanks for calling ' + settings.business_name + '. Goodbye.')}</Say><Hangup/></Response>"
        )
    if settings.manager_phone:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<Response>\n"
            f"  <Say>{escape('Connecting you to our manager now.')}</Say>\n"
            f"  <Dial timeout=\"30\" answerOnBridge=\"true\">{escape(settings.manager_phone)}</Dial>\n"
            "</Response>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        f"  <Say>{escape('Our manager is unavailable right now. Please call back during service hours.')}</Say>\n"
        "  <Hangup/>\n"
        "</Response>"
    )


def build_error_twiml(message: str = "Sorry, we cannot take your call right now. Please try again later.") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f"<Response><Say>{escape(message)}</Say><Hangup/></Response>"
    )
