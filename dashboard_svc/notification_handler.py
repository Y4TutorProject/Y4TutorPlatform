import hashlib
import hmac
import json
from urllib.parse import urlencode

import requests
from flask import current_app


def send_new_message_notification(
    recipient_id,
    recipient_role,
    actor_id,
    actor_name,
):
    """Send an in-app notification when a message is sent.

    The message text is intentionally not sent to the notification service.
    """
    required_values = {
        "recipient_id": recipient_id,
        "recipient_role": recipient_role,
        "actor_id": actor_id,
    }
    if any(not isinstance(value, str) or not value.strip()
           for value in required_values.values()):
        raise ValueError("Recipient, actor, and chat details are required")
    if not isinstance(actor_name, str) or not actor_name.strip():
        actor_name = actor_id

    query = urlencode({"user_id": actor_id, "username": actor_name})
    payload = {
        "recipient_id": recipient_id,
        "recipient_role": recipient_role,
        "actor_id": actor_id,
        "payload": {
            "actor_name": actor_name,
            "link": f"/getmessages?{query}",
        },
    }
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(
        current_app.config["DASHBOARD_SHARED_SECRET"].encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()
    response = requests.post(
        current_app.config["NOTIFICATIONS_API_URL"].rstrip("/")
        + "/send_notification/message_new",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Dashboard-Signature": signature,
        },
        timeout=5,
    )
    response.raise_for_status()
    return response.json()