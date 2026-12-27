
import hashlib
import hmac

from flask import Blueprint, current_app, jsonify, request

notifications = Blueprint("notifications", __name__)


@notifications.get("/health")
def health_check():
    """Health check endpoint for the notification service."""
    return {"status": "ok"}, 200

@notifications.post("/send_notification/<notification_type>")
def send_notification(notification_type):
    """Create a notification from a recipient ID, role, and optional context."""
    secret = current_app.config.get("DASHBOARD_SHARED_SECRET")
    signature = request.headers.get("X-Dashboard-Signature", "")
    if not secret or not signature:
        return jsonify(error="Trusted dashboard authentication required."), 401
    digest = hmac.new(
        secret.encode("utf-8"),
        request.get_data(cache=True),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(signature, digest):
        return jsonify(error="Trusted dashboard authentication required."), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Request body must be a JSON object."), 400
    recipient_id = data.get("recipient_id")
    recipient_role = data.get("recipient_role")
    if not isinstance(recipient_id, str) or not recipient_id.strip():
        return jsonify(error="recipient_id is required."), 400
    if not isinstance(recipient_role, str) or not recipient_role.strip():
        return jsonify(error="recipient_role is required."), 400

    service = current_app.extensions["notification_service"]
    try:
        notification = service.send_notification(
            notification_type=notification_type,
            recipient_id=recipient_id,
            recipient_role=recipient_role,
            recipient_email=data.get("recipient_email"),
            actor_id=data.get("actor_id"),
            payload=data.get("payload"),
        )
    except ValueError as error:
        return jsonify(error=str(error)), 400
    return jsonify(notification), 201
