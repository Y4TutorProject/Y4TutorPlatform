
import hashlib
import hmac

from flask import Blueprint, current_app, jsonify, request

notifications = Blueprint("notifications", __name__)


def trusted_dashboard_request():
    secret = current_app.config.get("DASHBOARD_SHARED_SECRET")
    signature = request.headers.get("X-Dashboard-Signature", "")
    if not isinstance(secret, str) or not secret or not signature:
        return False
    message = f"{request.method}:{request.path}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, digest)


@notifications.get("/health")
def health_check():
    """Health check endpoint for the notification service."""
    return {"status": "ok"}, 200

def trusted_dashboard_body():
    secret = current_app.config.get("DASHBOARD_SHARED_SECRET")
    signature = request.headers.get("X-Dashboard-Signature", "")
    if not secret or not signature:
        return False
    digest = hmac.new(
        secret.encode("utf-8"),
        request.get_data(cache=True),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature, digest)


@notifications.post("/send_notification/<notification_type>")
def send_notification(notification_type):
    """Create a notification from a recipient ID, role, and optional context."""
    if not trusted_dashboard_body():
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
    recipient_email = data.get("recipient_email")
    if recipient_email is None:
        recipient_email = service.email_lookup(recipient_id)

    try:
        notification = service.send_notification(
            notification_type=notification_type,
            recipient_id=recipient_id,
            recipient_role=recipient_role,
            recipient_email=recipient_email,
            actor_id=data.get("actor_id"),
            payload=data.get("payload"),
        )
    except ValueError as error:
        return jsonify(error=str(error)), 400
    return jsonify(notification), 201


@notifications.post("/send_notification_batch/<notification_type>")
def send_notification_batch(notification_type):
    """Send a notification to multiple recipients with retry protection."""
    if not trusted_dashboard_body():
        return jsonify(error="Trusted dashboard authentication required."), 401
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Request body must be a JSON object."), 400
    try:
        result = current_app.extensions["notification_service"].send_notification_batch(
            notification_type=notification_type,
            batch_id=data.get("batch_id"),
            recipient_ids=data.get("recipient_ids"),
            recipient_role=data.get("recipient_role"),
            actor_id=data.get("actor_id"),
            payload=data.get("payload"),
        )
    except ValueError as error:
        return jsonify(error=str(error)), 400
    status = 409 if result["conflicted"] else 503 if result["failed"] else 202
    return jsonify(result), status


@notifications.get("/user_notifications/<id>")
def get_user_notifications(id):
    """Retrieve notifications for a specific user by ID."""
    if not trusted_dashboard_request():
        return jsonify(error="Trusted dashboard authentication required."), 401
    service = current_app.extensions["notification_service"]
    try:
        notifications = service.get_notifications(recipient_id=id)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    return jsonify(notifications), 200


@notifications.get("/user_notifications/<id>/unread_count")
def unread_count(id):
    if not trusted_dashboard_request():
        return jsonify(error="Trusted dashboard authentication required."), 401
    return jsonify(count=current_app.extensions["notification_dao"].unread_count(id))


@notifications.post("/user_notifications/<id>/read")
def mark_notifications_read(id):
    if not trusted_dashboard_request():
        return jsonify(error="Trusted dashboard authentication required."), 401
    return jsonify(marked=current_app.extensions["notification_dao"].mark_all_read(id))