from datetime import datetime, timedelta, timezone

from flask import jsonify, request

MAX_USER_MESSAGE_LENGTH = 1000
MUTE_DAYS = (1, 7, 30)
ACTIONS = ("warn", "mute", "suspend")


def action_from_request(data):
    """Read what to do to the reported user when resolving a ticket.

    Returns (action, error). action is None for no action, or {type, message, muteDays}.
    """
    kind = data.get("action")
    if kind is None:
        return None, None
    if kind not in ACTIONS:
        return None, f"action must be one of: {', '.join(ACTIONS)}"
    if kind == "suspend":
        return {"type": kind, "message": None, "muteDays": None}, None
    message = data.get("userMessage")
    if not isinstance(message, str) or not message.strip():
        return None, "userMessage is required to warn or mute someone"
    message = message.strip()
    if len(message) > MAX_USER_MESSAGE_LENGTH:
        return None, f"userMessage must be {MAX_USER_MESSAGE_LENGTH} characters or fewer"
    days = data.get("muteDays") if kind == "mute" else None
    if kind == "mute" and (type(days) is not int or days not in MUTE_DAYS):
        return None, f"muteDays must be one of: {', '.join(map(str, MUTE_DAYS))}"
    return {"type": kind, "message": message, "muteDays": days}, None


def save_sanction(dao, ticket, action):
    """Save a warning or mute for the reported user. Returns when a mute ends, or None for a warning."""
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(days=action["muteDays"])).isoformat() if action["type"] == "mute" else None
    dao.save_sanction({
        "id": ticket.id,  # a ticket is resolved once, so it has at most one
        "userId": ticket.reportedUserId,
        "type": action["type"],
        "message": action["message"],
        "createdAt": now.isoformat(),
        "expiresAt": expires_at,
        "acknowledgedAt": None,
    })
    return expires_at


def register_sanction_routes(app, dao, auth):
    """Warnings and mutes, for the person they are about and for messaging (YGPT-113)."""

    def _now():
        return datetime.now(timezone.utc).isoformat()

    @app.route('/sanctions/me', methods=['GET'])
    def my_sanctions():
        """The signed-in user's unread warnings and current mute. Never says who reported them."""
        user = auth.authenticate(request.cookies.get("tutor_session"), request.headers.get("User-Agent", ""))
        mute = dao.get_active_mute(user["id"], _now())
        return jsonify({
            "warnings": [{field: warning[field] for field in ("id", "message", "createdAt")}
                         for warning in dao.list_unread_warnings(user["id"])],
            "mute": {field: mute[field] for field in ("message", "expiresAt")} if mute else None,
        }), 200

    @app.route('/sanctions/me/<sanction_id>/acknowledge', methods=['POST'])
    def acknowledge_warning(sanction_id):
        """Mark one of the signed-in user's own warnings as read, so it stops being shown."""
        user = auth.verify(request.cookies.get("tutor_session"), request.headers.get("User-Agent", ""),
                           request.headers.get("X-CSRFToken"))
        if not dao.acknowledge_warning(sanction_id, user["id"], _now()):
            return jsonify({"error": "Warning not found"}), 404
        return jsonify({"acknowledged": True}), 200

    @app.route('/internal/mutes', methods=['POST'])
    def check_mute():
        """Tell messaging whether someone is muted. Signed like reports."""
        data = request.get_json(silent=True)
        user_id = data.get("userId") if isinstance(data, dict) else None
        if not isinstance(user_id, str) or not user_id:
            return jsonify({"error": "userId is required"}), 400
        mute = dao.get_active_mute(user_id, _now())
        return jsonify({"mutedUntil": mute["expiresAt"] if mute else None}), 200
