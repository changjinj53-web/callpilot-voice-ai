"""TwiML output and Twilio signature validation."""

from __future__ import annotations

import base64
import hashlib
import hmac

from app.security import compute_signature, valid_signature
from app.twiml import build_connect_twiml, build_handoff_twiml, websocket_url


def test_websocket_url():
    assert websocket_url("https://abc.ngrok.app") == "wss://abc.ngrok.app/ws"
    assert websocket_url("https://abc.ngrok.app/") == "wss://abc.ngrok.app/ws"
    assert websocket_url("http://localhost:8000") == "ws://localhost:8000/ws"
    assert websocket_url("") == ""


def test_connect_twiml_points_relay_at_socket(settings):
    xml = build_connect_twiml(settings)
    assert "<ConversationRelay" in xml
    assert 'url="wss://callpilot.example.com/ws"' in xml
    assert 'ttsProvider="ElevenLabs"' in xml
    assert 'interruptSensitive="true"' in xml
    assert 'dtmfDetection="true"' in xml
    assert 'action="https://callpilot.example.com/twilio/handoff"' in xml
    assert "Hanok Grill" in xml
    assert 'name="flow"' in xml


def test_greeting_is_escaped(settings):
    import xml.etree.ElementTree as ET
    from dataclasses import replace

    loud = replace(settings, welcome_greeting='Welcome to {business} & "friends"')
    xml = build_connect_twiml(loud)
    assert "&amp;" in xml  # the ampersand must not break the XML
    root = ET.fromstring(xml)
    relay = root.find("./Connect/ConversationRelay")
    assert relay is not None
    assert relay.get("welcomeGreeting") == 'Welcome to Hanok Grill & "friends"'


def test_handoff_twiml_without_manager(settings):
    xml = build_handoff_twiml(settings)
    assert "<Dial" not in xml
    assert "<Hangup/>" in xml


def test_handoff_twiml_with_manager(settings):
    from dataclasses import replace

    with_manager = replace(settings, manager_phone="+821099990000")
    xml = build_handoff_twiml(with_manager)
    assert "<Dial" in xml and "+821099990000" in xml


def test_signature_roundtrip():
    token = "12345"
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    params = {"CallSid": "CA1234567890ABCDE", "Caller": "+12349013030", "Digits": "1234"}
    signature = compute_signature(token, url, params)
    assert valid_signature(token, url, params, signature)
    assert not valid_signature(token, url, params, signature[:-2] + "==")
    assert not valid_signature(token, url, {**params, "Digits": "9999"}, signature)
    assert not valid_signature("", url, params, signature)


def test_signature_matches_twilio_documented_example():
    """Vector from Twilio's 'Validate requests' documentation."""
    token = "12345"
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    params = {
        "CallSid": "CA1234567890ABCDE",
        "Caller": "+12349013030",
        "Digits": "1234",
        "From": "+12349013030",
        "To": "+18005551212",
    }
    expected = "0/KCTR6DLpKmkAf8muzZqo1nDgQ="
    payload = url + "".join(f"{key}{params[key]}" for key in sorted(params))
    digest = hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()
    assert base64.b64encode(digest).decode() == expected
    assert compute_signature(token, url, params) == expected
