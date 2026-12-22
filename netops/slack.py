"""Slack: post an approval request with Approve / Reject buttons, and verify Slack's signed callbacks.

Real mode: SLACK_BOT_TOKEN + SLACK_CHANNEL (chat.postMessage) and SLACK_SIGNING_SECRET for callbacks.
Mock mode: messages are kept in OUTBOX so tests and demos can inspect them.
"""
import hashlib
import hmac
import json
import os
import time

import httpx

OUTBOX: list[dict] = []
MAX_AGE_SECONDS = 300


def approval_blocks(incident: dict, hypothesis: dict, actions: list[dict]) -> list[dict]:
    lines = "\n".join(f"• *{a['action']}* {json.dumps(a['args'])} — risk {a['risk']}" for a in actions)
    value = lambda decision: json.dumps({"incident_id": incident["id"], "decision": decision})
    return [
        {"type": "header", "text": {"type": "plain_text", "text": f"{incident['severity']} {incident['id']}: approval needed"}},
        {"type": "section", "text": {"type": "mrkdwn", "text":
            f"*Root cause:* {hypothesis['root_cause']} on `{hypothesis['device']}` "
            f"(confidence {hypothesis['confidence']:.0%})\n*Impact:* {incident['blast_radius']} sites\n{hypothesis['summary']}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Proposed actions*\n{lines}"}},
        {"type": "actions", "elements": [
            {"type": "button", "style": "primary", "text": {"type": "plain_text", "text": "Approve"}, "action_id": "approve", "value": value("approve")},
            {"type": "button", "style": "danger", "text": {"type": "plain_text", "text": "Reject"}, "action_id": "reject", "value": value("reject")},
        ]},
    ]


def post_message(text: str, blocks: list | None = None) -> str:
    token, channel = os.getenv("SLACK_BOT_TOKEN"), os.getenv("SLACK_CHANNEL")
    if not token or not channel:
        OUTBOX.append({"text": text, "blocks": blocks})
        return "outbox"
    response = httpx.post("https://slack.com/api/chat.postMessage", timeout=5,
                          headers={"Authorization": f"Bearer {token}"},
                          json={"channel": channel, "text": text, "blocks": blocks})
    response.raise_for_status()
    if not response.json().get("ok"):
        raise RuntimeError(f"Slack error: {response.json().get('error')}")
    return "slack"


def outcome_blocks(incident_id: str, state: dict | None, approver: str, error: str | None = None) -> list[dict]:
    """What replaces the buttons after a decision, so nobody clicks twice and the channel sees the result."""
    if error:
        text = f"*{incident_id}*: {error}"
    else:
        decision = (state.get("decision") or {}).get("decision", "?")
        executed = ", ".join(e.get("action", "?") if isinstance(e, dict) else str(e) for e in state.get("executed") or []) or "nothing"
        icon = "✅" if decision == "approve" else "🛑"
        text = (f"{icon} *{incident_id}* {decision}d by {approver}\n*Executed:* {executed}\n"
                f"*Resolved:* {'yes' if state.get('resolved') else 'no'} · *Ticket:* {state.get('ticket') or '–'}")
    return [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]


def update_message(response_url: str | None, text: str, blocks: list) -> str:
    """Replace the approval message via Slack's response_url (only ever a hooks.slack.com address)."""
    if not response_url or not response_url.startswith("https://hooks.slack.com/"):
        OUTBOX.append({"text": text, "blocks": blocks, "replace_original": True})
        return "outbox"
    httpx.post(response_url, timeout=5, json={"replace_original": True, "text": text, "blocks": blocks}).raise_for_status()
    return "slack"


def verify_signature(signing_secret: str, timestamp: str, body: bytes, signature: str, now: float | None = None) -> bool:
    """Slack signs every callback: v0=HMAC_SHA256(secret, "v0:{timestamp}:{body}"). Old timestamps are
    rejected so a captured request can't be replayed later."""
    try:
        age = abs((now or time.time()) - int(timestamp))
    except (TypeError, ValueError):
        return False
    if age > MAX_AGE_SECONDS:
        return False
    expected = "v0=" + hmac.new(signing_secret.encode(), f"v0:{timestamp}:".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")
