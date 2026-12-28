"""Sends session events to reviews_svc and payments_svc (YGPT-155, YGPT-156).

Events are saved on the session in the same write as the change they describe,
and sent by worker.py. One that fails is sent again, so a cancelled session is
always refunded even if payments_svc was down (YGPT-92).

The JSON body is signed with a shared secret so the receiving service knows it
came from sessions_svc. If a service has no URL set, its events are not saved.
"""
import hashlib
import hmac
import json

import requests

SESSION_BOOKED = "session.booked"
SESSION_COMPLETED = "session.completed"
SESSION_CANCELLED = "session.cancelled"
# A reschedule at a lower price, so payments refunds the difference.
SESSION_REPRICED = "session.repriced"

# Which service needs to hear about which event.
EVENT_TARGETS = {
    SESSION_BOOKED: ["PAYMENTS_API_URL"],
    SESSION_COMPLETED: ["REVIEWS_API_URL", "PAYMENTS_API_URL"],
    SESSION_CANCELLED: ["PAYMENTS_API_URL"],
    SESSION_REPRICED: ["PAYMENTS_API_URL"],
}


def events_to_send(config, event):
    """The entries to save with a session so that worker.py sends this event."""
    if not config.get("EVENTS_SHARED_SECRET"):
        return []
    return [{"event": event, "target": target} for target in EVENT_TARGETS[event] if config.get(target)]


def send_event(config, event, target, session):
    """POST a signed event to one service. Raises requests.RequestException if it was not accepted."""
    body = json.dumps(
        {"event": event, "session": session.to_dict()},
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hmac.new(config["EVENTS_SHARED_SECRET"].encode("utf-8"), body, hashlib.sha256).hexdigest()
    response = requests.post(
        config[target].rstrip("/") + "/events/sessions",
        data=body,
        headers={"Content-Type": "application/json", "X-Sessions-Signature": signature},
        timeout=5,
    )
    response.raise_for_status()
