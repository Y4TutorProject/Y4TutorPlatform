import hashlib
import hmac
import os
import uuid
from datetime import datetime, timezone

from flask import Flask, jsonify, request

from sessions_svc.accounts_client import AccountsUnavailable, get_restrictions
from sessions_svc.events_client import (
    SESSION_BOOKED,
    SESSION_CANCELLED,
    SESSION_COMPLETED,
    send_event,
)
from sessions_svc.models.Session import Session
from sessions_svc.objects.SessionStatus import SessionStatus

REQUIRED_FIELDS = ["tutorId", "studentId", "moduleId", "startTime", "endTime", "price"]


def _is_upcoming(session, now):
    """Whether a session has not started. Times are not checked when booking, so an unreadable one counts."""
    try:
        start = datetime.fromisoformat(session.startTime)
    except (TypeError, ValueError):
        return True
    return (start if start.tzinfo else start.replace(tzinfo=timezone.utc)) > now


def create_app(config=None, dao=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DASHBOARD_SHARED_SECRET=os.environ.get("DASHBOARD_SHARED_SECRET"),
        # Signs requests from moderation to cancel sessions.
        MODERATION_SHARED_SECRET=os.environ.get("MODERATION_SHARED_SECRET"),
        # For checking that both people may take part in a new session.
        USERS_API_URL=os.environ.get("USERS_API_URL"),
        COLLEGE_SYNC_TOKEN=os.environ.get("COLLEGE_SYNC_TOKEN"),
        EVENTS_SHARED_SECRET=os.environ.get("EVENTS_SHARED_SECRET"),
        REVIEWS_API_URL=os.environ.get("REVIEWS_API_URL"),
        PAYMENTS_API_URL=os.environ.get("PAYMENTS_API_URL"),
    )
    if config:
        app.config.update(config)

    # Tests pass in a dao backed by mongomock; otherwise connect to the real database.
    if dao is None:
        from sessions_svc.sessions_dao.MongoSessionsDAO import MongoSessionsDAO
        dao = MongoSessionsDAO()
        dao.connect_to_database()
        dao.setup_database()

    def _request_is_trusted(secret, signature):
        """Same check as messaging_svc: the calling service signs the request body."""
        if not secret or not signature:
            return False
        digest = hmac.new(
            secret.encode("utf-8"), request.get_data(cache=True), hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(signature, digest)

    @app.before_request
    def require_signature():
        """Moderation signs /internal/ requests and the dashboard signs the rest, each with its own secret."""
        if request.endpoint == "health":
            return None
        caller = "Moderation" if request.path.startswith("/internal/") else "Dashboard"
        if not _request_is_trusted(app.config[f"{caller.upper()}_SHARED_SECRET"],
                                   request.headers.get(f"X-{caller}-Signature")):
            return jsonify({"error": "Unauthorized"}), 401
        return None

    @app.route('/health', methods=['GET'])
    def health():
        return jsonify({'status': 'healthy'}), 200

    def _booking_error(tutor_id, student_id):
        """Why these two people cannot book a session, as a response, or None (YGPT-116).

        The tutor's message does not say whether they are suspended, banned or removed.
        """
        try:
            tutor = get_restrictions(app.config, tutor_id)
            student = get_restrictions(app.config, student_id)
        except AccountsUnavailable as error:
            app.logger.warning("Booking check failed (%s)", error)
            return jsonify({"error": "Booking is unavailable right now. Try again soon."}), 503
        if student is None or student["suspended"]:
            return jsonify({"error": "Your account cannot book sessions."}), 403
        if tutor is None or tutor["suspended"] or tutor["tutorRemoved"]:
            return jsonify({"error": "This tutor is not available for booking."}), 409
        return None

    @app.route('/sessions', methods=['POST'])
    def create_session():
        """Create a booked session. YGPT-34 builds the real booking flow on top of this."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Expected a JSON object"}), 400

        missing = [field for field in REQUIRED_FIELDS if data.get(field) in (None, "")]
        if missing:
            return jsonify({"error": f"Missing fields: {', '.join(missing)}"}), 400
        if data["tutorId"] == data["studentId"]:
            return jsonify({"error": "tutorId and studentId must be different"}), 400
        price = data["price"]
        if isinstance(price, bool) or not isinstance(price, int) or price < 0:
            return jsonify({"error": "price must be a whole number of cents, 0 or more"}), 400

        error = _booking_error(data["tutorId"], data["studentId"])
        if error:
            return error

        session = Session({
            "id": str(uuid.uuid4()),
            "tutorId": data["tutorId"],
            "studentId": data["studentId"],
            "moduleId": data["moduleId"],
            "startTime": data["startTime"],
            "endTime": data["endTime"],
            "status": SessionStatus.BOOKED.value,
            "price": price,
        })
        dao.add_session(session)
        send_event(app.config, SESSION_BOOKED, session)
        return jsonify(session.to_dict()), 201

    @app.route('/sessions/<session_id>', methods=['GET'])
    def get_session(session_id):
        session = dao.get_session(session_id)
        if session is None:
            return jsonify({"error": "Session not found"}), 404
        return jsonify(session.to_dict()), 200

    def _finish_session(session_id, new_status, event):
        """Move a booked session to completed or cancelled, then send the event."""
        session = dao.get_session(session_id)
        if session is None:
            return jsonify({"error": "Session not found"}), 404
        if session.status != SessionStatus.BOOKED:
            return jsonify({"error": f"Session is already {session.status.value}"}), 409

        session.status = new_status
        dao.update_session(session)
        send_event(app.config, event, session)
        return jsonify(session.to_dict()), 200

    @app.route('/sessions/<session_id>/complete', methods=['POST'])
    def complete_session(session_id):
        return _finish_session(session_id, SessionStatus.COMPLETED, SESSION_COMPLETED)

    @app.route('/sessions/<session_id>/cancel', methods=['POST'])
    def cancel_session(session_id):
        return _finish_session(session_id, SessionStatus.CANCELLED, SESSION_CANCELLED)

    @app.route('/internal/cancel-upcoming', methods=['POST'])
    def cancel_upcoming():
        """Cancel a banned person's upcoming sessions, or the ones a removed tutor teaches (YGPT-116).

        Returns every session cancelled for the ticket, so moderation can retry
        without losing track of the ones already cancelled.
        """
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Expected a JSON object"}), 400
        user_id, ticket_id, tutor_only = data.get("userId"), data.get("ticketId"), data.get("tutorOnly")
        if not all(isinstance(value, str) and value for value in (user_id, ticket_id)) or not isinstance(tutor_only, bool):
            return jsonify({"error": "userId, ticketId and tutorOnly are required"}), 400
        now = datetime.now(timezone.utc)
        for session in dao.list_booked(user_id, tutor_only):
            if _is_upcoming(session, now) and dao.cancel_for_ticket(session.id, ticket_id):
                session.status = SessionStatus.CANCELLED
                send_event(app.config, SESSION_CANCELLED, session)
        return jsonify({"sessions": [session.to_dict() for session in dao.list_cancelled_for(ticket_id)]}), 200

    return app
