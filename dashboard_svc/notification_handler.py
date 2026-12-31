import hashlib
import hmac
import json
from urllib.parse import quote, urlencode

import requests
from flask import current_app


def get_notifications(recipient_id):
    """Retrieve notifications for a specific recipient."""
    path = f"/user_notifications/{quote(str(recipient_id), safe='')}"
    response = requests.get(
        current_app.config["NOTIFICATIONS_API_URL"].rstrip("/") + path,
        headers=_notification_headers("GET", f"/user_notifications/{recipient_id}"),
        timeout=5,
        allow_redirects=False,
    )
    response.raise_for_status()
    return response.json()


def _notification_headers(method, path):
    secret = current_app.config.get("DASHBOARD_SHARED_SECRET")
    if not isinstance(secret, str) or not secret:
        raise ValueError("DASHBOARD_SHARED_SECRET is required.")
    message = f"{method}:{path}".encode("utf-8")
    return {"X-Dashboard-Signature": hmac.new(
        secret.encode("utf-8"), message, hashlib.sha256
    ).hexdigest()}


def get_unread_count(recipient_id):
    path = f"/user_notifications/{quote(str(recipient_id), safe='')}/unread_count"
    response = requests.get(
        current_app.config["NOTIFICATIONS_API_URL"].rstrip("/") + path,
        headers=_notification_headers(
            "GET", f"/user_notifications/{recipient_id}/unread_count"
        ),
        timeout=5,
        allow_redirects=False,
    )
    response.raise_for_status()
    return response.json()["count"]


def mark_notifications_read(recipient_id):
    path = f"/user_notifications/{quote(str(recipient_id), safe='')}/read"
    response = requests.post(
        current_app.config["NOTIFICATIONS_API_URL"].rstrip("/") + path,
        headers=_notification_headers("POST", f"/user_notifications/{recipient_id}/read"),
        timeout=5,
        allow_redirects=False,
    )
    response.raise_for_status()
    return response.json()["marked"]


def post_notification(notification_type, payload, endpoint="send_notification"):
    """Sign a notification payload with the dashboard secret and send it to the notification service."""
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(
        current_app.config["DASHBOARD_SHARED_SECRET"].encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()
    response = requests.post(
        current_app.config["NOTIFICATIONS_API_URL"].rstrip("/")
        + f"/{endpoint}/{notification_type}",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Dashboard-Signature": signature,
        },
        timeout=5,
    )
    response.raise_for_status()
    return response.json()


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
    return post_notification("message_new", payload)


def send_ticket_update_notification(
    notification_type,
    recipient_id,
    actor_id,
    actor_name,
    ticket_id,
):
    """Send an in-app notification to a student about their help ticket.

    """
    required_values = {
        "recipient_id": recipient_id,
        "actor_id": actor_id,
        "ticket_id": ticket_id,
    }
    if any(not isinstance(value, str) or not value.strip()
           for value in required_values.values()):
        raise ValueError("Recipient, actor, and ticket details are required")
    if not isinstance(actor_name, str) or not actor_name.strip():
        actor_name = actor_id

    ticket_payload = {
        "actor_name": actor_name,
        "ticket_id": ticket_id
    }
    if notification_type == "ticket_updated":
        # The updated message links back to the student's own tickets page. 
        ticket_payload["link"] = "/help"
    payload = {
        "recipient_id": recipient_id,
        "recipient_role": "student",
        "actor_id": actor_id,
        "payload": ticket_payload,
    }
    return post_notification(notification_type, payload)

def send_proposal_created_notification(
    request_id,
    actor_id,
    actor_name,
    recipient_id,
):
    payload = {
        "request_id": request_id,
        "tutor_name": actor_name
    }
    body = {
        "recipient_id": recipient_id,
        "recipient_role": "student",
        "actor_id": actor_id,
        "payload": payload
    }
    return post_notification("tutor_request_created", body)

def send_create_request_notification(
    request_id,
    module_id,
    actor_id,
    student_name,
):
    # Imported here because the routes package imports this module.
    from .routes.sessions import module_tutor_ids, _student_modules

    recipient_ids = [tutor_id for tutor_id in module_tutor_ids(module_id) if tutor_id != actor_id]
    module = _student_modules().get(module_id)
    if not module:
        raise ValueError("Invalid module ID")
    payload = {
        "batch_id": f"tu                     toring-request-{request_id}",
        "recipient_ids": recipient_ids,
        "module_id": module_id,
        "actor_id": actor_id,  
        "recipient_role": "tutor",
        "payload": {
            "request_id": request_id,
            "student_name": student_name,
            "module_name": module,
        }
    }
    return post_notification("tutor_request_created", payload, "send_notification_batch")


