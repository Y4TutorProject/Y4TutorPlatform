"""Notifications from other services, passed on to notification_svc (decision 038).

Only the dashboard talks to notification_svc, so payments_svc and reviews_svc send their
notifications here, signed with NOTIFICATIONS_SHARED_SECRET. This checks each one against the
types those services may send and passes it on as the dashboard's other notifications are.

Each notification has a key from its service. The key is saved in the payload, where it isn't
shown. When a service tries one again, this first looks for the key in the person's newest
notifications. If it is there, the earlier try was saved, as happens when the email after it
failed or took too long, so it isn't sent a second time.
"""
import hashlib
import hmac

import requests
from flask import Blueprint, current_app, jsonify, request

from ..notification_handler import get_notifications, post_notification

bp = Blueprint("service_notifications", __name__)

# The types other services may send, the role who gets each, and the payload values each uses.
SERVICE_TYPES = {
    "review_requested": ({"student", "tutor"}, {"session_date", "closes_on"}),
    "review_received": ({"student", "tutor"}, {"rating"}),
    "payment_received": ({"tutor"}, {"amount", "session_date", "session_time"}),
    "tip_received": ({"tutor"}, {"amount", "session_date", "session_time"}),
    "refund_issued": ({"student"}, {"amount", "session_date", "session_time"}),
    "payout_sent": ({"tutor"}, {"amount"}),
}
MAX_KEY, MAX_VALUE = 200, 100


def _signed():
    secret = current_app.config.get("NOTIFICATIONS_SHARED_SECRET")
    signature = request.headers.get("X-Service-Signature")
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), request.get_data(cache=True), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature.encode(), expected.encode())


def _text(value, most):
    return isinstance(value, str) and 0 < len(value.strip()) <= most


def _already_saved(recipient_id, key):
    """Whether one of the person's newest notifications has this key."""
    items = get_notifications(recipient_id).get("items") or []
    return any((item.get("payload") or {}).get("ref") == key for item in items)


@bp.post("/internal/notifications")
def pass_on():
    if not _signed():
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON"}), 400
    kind, key, recipient_id, role = data.get("type"), data.get("key"), data.get("recipientId"), data.get("role")
    payload = data.get("payload")
    if kind not in SERVICE_TYPES:
        return jsonify({"error": "This notification type can't be sent here."}), 400
    roles, fields = SERVICE_TYPES[kind]
    if not _text(key, MAX_KEY) or not _text(recipient_id, MAX_KEY) or role not in roles:
        return jsonify({"error": "key, recipientId and a role allowed for this type are required."}), 400
    if not isinstance(payload, dict) or not set(payload) <= fields or not all(
            _text(value, MAX_VALUE) or (type(value) is int and 1 <= value <= 5) for value in payload.values()):
        return jsonify({"error": f"The payload can only have {', '.join(sorted(fields))}."}), 400

    try:
        if data.get("retry") is True and _already_saved(recipient_id, key):
            return jsonify({"sent": True, "alreadySent": True}), 200
        post_notification(kind, {"recipient_id": recipient_id, "recipient_role": role,
                                 "payload": {**payload, "ref": key}})
    except requests.HTTPError as error:
        status = error.response.status_code if error.response is not None else 502
        if 400 <= status < 500:
            current_app.logger.warning("notification_svc refused %s with %s", key, status)
            return jsonify({"error": "notification_svc refused this notification."}), 400
        return jsonify({"error": "Notifications are unavailable right now."}), 502
    except (requests.RequestException, ValueError):
        return jsonify({"error": "Notifications are unavailable right now."}), 502
    return jsonify({"sent": True}), 201
