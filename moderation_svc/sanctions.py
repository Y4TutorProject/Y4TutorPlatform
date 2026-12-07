from datetime import datetime, timedelta, timezone

from flask import jsonify, request

from moderation_svc.users_auth import AuthenticationError, admin_college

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


def find_username(dao, auth, user_id):
    """Look up a reported person's name when their report had none, and save it on their tickets.

    Uses the signed-in admin's session. Returns None if they may not see it or the lookup fails.
    """
    try:
        code, body = auth.check_can_moderate(
            request.cookies.get("tutor_session"), request.headers.get("User-Agent", ""), user_id)
    except AuthenticationError:
        return None
    username = (body.get("user") or {}).get("username") if code == 200 else None
    if username:
        dao.set_reported_username(user_id, username)
    return username


def register_sanction_routes(app, dao, auth):
    """Warnings and mutes, for the person they are about, admins and messaging (YGPT-113)."""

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

    @app.route('/mutes', methods=['GET'])
    def list_mutes():
        """Everyone muted now: in the admin's college, or in every college for platform admins."""
        college = admin_college(auth.authenticate(
            request.cookies.get("tutor_session"), request.headers.get("User-Agent", "")))
        people = {}
        for mute, ticket in dao.list_active_mutes(_now(), college):
            # Someone muted more than once is listed once, with the mute that ends last.
            people.setdefault(mute["userId"], {
                "userId": mute["userId"],
                "username": ticket.reportedUsername,
                "collegeId": ticket.collegeId,
                "ticketId": ticket.id,
                "message": mute["message"],
                "mutedAt": mute["createdAt"],
                "mutedUntil": mute["expiresAt"],
                "mutedByUsername": (ticket.resolution or {}).get("byUsername"),
            })
        for person in people.values():
            person["username"] = person["username"] or find_username(dao, auth, person["userId"])
        return jsonify({"mutes": list(people.values())}), 200

    @app.route('/mutes/<user_id>/end', methods=['POST'])
    def end_mute(user_id):
        """Unmute someone now. Ends all their mutes that this admin can see."""
        user = auth.verify(request.cookies.get("tutor_session"), request.headers.get("User-Agent", ""),
                           request.headers.get("X-CSRFToken"))
        college = admin_college(user)
        if user_id == user["id"]:
            return jsonify({"error": "You cannot unmute yourself"}), 403
        now = _now()
        mutes = dao.list_active_mutes(now, college, user_id)
        if not mutes:
            return jsonify({"error": "This person is not muted"}), 404
        dao.end_mutes([mute["id"] for mute, _ in mutes], now, user)
        return jsonify({"unmuted": True}), 200

    @app.route('/internal/can-send', methods=['POST'])
    def check_can_send():
        """Tell messaging about a mute or suspension that should stop someone sending. Signed like reports."""
        data = request.get_json(silent=True)
        user_id = data.get("userId") if isinstance(data, dict) else None
        if not isinstance(user_id, str) or not user_id:
            return jsonify({"error": "userId is required"}), 400
        mute = dao.get_active_mute(user_id, _now())
        return jsonify({"mutedUntil": mute["expiresAt"] if mute else None,
                        "suspendedAt": dao.get_suspended_at(user_id)}), 200
