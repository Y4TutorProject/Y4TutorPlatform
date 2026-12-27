import hashlib
import hmac
import os
import uuid
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request

from sessions_svc.accounts_client import AccountsUnavailable, get_restrictions
from sessions_svc.events_client import SESSION_BOOKED, SESSION_CANCELLED, SESSION_COMPLETED, events_to_send
from sessions_svc.models.Session import Session
from sessions_svc.objects.SessionStatus import SessionStatus

PROPOSAL_TEXT_FIELDS = ["tutorId", "studentId", "moduleId", "moduleName"]
MIN_PRICE = 50  # cents; Stripe refuses less
MAX_PRICE = 100_000
MAX_LENGTH = timedelta(hours=8)


def _utc_time(value):
    """A timestamp with a timezone as a UTC string, or None. One format keeps the strings in time order."""
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc).replace(microsecond=0).isoformat() if parsed.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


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
        # Turns on the routes behind the test buttons. Keep it off in deployment.
        DEV_MODE=os.environ.get("DEV_MODE", "false").lower() == "true",
    )
    if config:
        app.config.update(config)

    # Tests pass in a dao backed by mongomock; otherwise connect to the real database.
    if dao is None:
        from sessions_svc.sessions_dao.MongoSessionsDAO import MongoSessionsDAO
        dao = MongoSessionsDAO()
        dao.connect_to_database()
        dao.setup_database()

    app.extensions["sessions_dao"] = dao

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
        """Payments and moderation sign /internal/ requests and the dashboard signs the rest."""
        if request.endpoint == "health":
            return None
        if request.path.startswith("/internal/payments/"):
            caller, secret = "Payments", "EVENTS_SHARED_SECRET"
        elif request.path.startswith("/internal/"):
            caller, secret = "Moderation", "MODERATION_SHARED_SECRET"
        else:
            caller, secret = "Dashboard", "DASHBOARD_SHARED_SECRET"
        if not _request_is_trusted(app.config[secret],
                                   request.headers.get(f"X-{caller}-Signature")):
            return jsonify({"error": "Unauthorized"}), 401
        return None

    @app.route('/health', methods=['GET'])
    def health():
        return jsonify({'status': 'healthy'}), 200

    def _who_is_unavailable(tutor_id, student_id):
        """"tutor" or "student" if an admin action stops them taking part, or None (YGPT-116)."""
        tutor = get_restrictions(app.config, tutor_id)
        if tutor is None or tutor["suspended"] or tutor["tutorRemoved"]:
            return "tutor"
        student = get_restrictions(app.config, student_id)
        if student is None or student["suspended"]:
            return "student"
        return None

    def _accounts_unavailable(error):
        app.logger.warning("Account check failed (%s)", error)
        return jsonify({"error": "Booking is unavailable right now. Try again soon."}), 503

    def _account_error(proposal, asked_by):
        """Why this pair cannot have a session, worded for the person asking, or None."""
        try:
            unavailable = _who_is_unavailable(proposal["tutorId"], proposal["studentId"])
        except AccountsUnavailable as error:
            return _accounts_unavailable(error)
        if unavailable is None:
            return None
        if unavailable == asked_by:
            return jsonify({"error": "Your account cannot book sessions."}), 403
        return jsonify({"error": f"This {unavailable} is not available for booking."}), 409

    @app.route('/proposals', methods=['POST'])
    def create_proposal():
        """A student asks a tutor for a session. It has no price until the tutor accepts."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Expected a JSON object"}), 400
        if not all(isinstance(data.get(field), str) and data[field].strip() for field in PROPOSAL_TEXT_FIELDS):
            return jsonify({"error": "A tutor and module are required."}), 400
        if data["tutorId"] == data["studentId"]:
            return jsonify({"error": "You cannot request a session with yourself."}), 400
        start, end = _utc_time(data.get("startTime")), _utc_time(data.get("endTime"))
        now = datetime.now(timezone.utc)
        if not start or not end:
            return jsonify({"error": "A start and end time are required."}), 400
        if datetime.fromisoformat(start) <= now:
            return jsonify({"error": "The session must start in the future."}), 400
        if not timedelta(0) < datetime.fromisoformat(end) - datetime.fromisoformat(start) <= MAX_LENGTH:
            return jsonify({"error": "The session must end after it starts, and last 8 hours at most."}), 400

        proposal = {
            "id": str(uuid.uuid4()),
            **{field: data[field] for field in PROPOSAL_TEXT_FIELDS},
            "startTime": start,
            "endTime": end,
            "price": None,
            "status": "requested",
            "closedBy": None,
            "createdAt": now.replace(microsecond=0).isoformat(),
        }
        error = _account_error(proposal, "student")
        if error:
            return error
        dao.add_proposal(proposal)
        return jsonify(proposal), 201

    @app.route('/proposals/<proposal_id>/accept', methods=['POST'])
    def accept_proposal(proposal_id):
        """The tutor accepts a request and sets the price. The student then pays to book it."""
        data = request.get_json(silent=True)
        data = data if isinstance(data, dict) else {}
        proposal = dao.get_proposal(proposal_id)
        if proposal is None:
            return jsonify({"error": "Session request not found"}), 404
        if data.get("userId") != proposal["tutorId"]:
            return jsonify({"error": "You are not the tutor for this session"}), 403
        price = data.get("price")
        if type(price) is not int or not MIN_PRICE <= price <= MAX_PRICE:
            return jsonify({"error": "The price must be between €0.50 and €1,000."}), 400
        if datetime.fromisoformat(proposal["startTime"]) <= datetime.now(timezone.utc):
            return jsonify({"error": "This start time has passed."}), 409
        error = _account_error(proposal, "tutor")
        if error:
            return error
        if not dao.move_proposal(proposal_id, "open", allowed=("requested",), price=price):
            return jsonify({"error": "This request is no longer waiting for an answer."}), 409
        return jsonify(dao.get_proposal(proposal_id)), 200

    @app.route('/proposals/<proposal_id>', methods=['GET'])
    def get_proposal(proposal_id):
        proposal = dao.get_proposal(proposal_id)
        if proposal is None:
            return jsonify({"error": "Session request not found"}), 404
        return jsonify(proposal), 200

    @app.route('/proposals/<proposal_id>/close', methods=['POST'])
    def close_proposal(proposal_id):
        """Either person turns down or takes back a request or offer that has not been paid for."""
        data = request.get_json(silent=True)
        user_id = data.get("userId") if isinstance(data, dict) else None
        proposal = dao.get_proposal(proposal_id)
        if proposal is None:
            return jsonify({"error": "Session request not found"}), 404
        if not user_id or user_id not in (proposal["tutorId"], proposal["studentId"]):
            return jsonify({"error": "You are not part of this session"}), 403
        closed_by = "tutor" if user_id == proposal["tutorId"] else "student"
        if not dao.move_proposal(proposal_id, "closed", allowed=("requested", "open"), closedBy=closed_by):
            return jsonify({"error": "This request is no longer open."}), 409
        return jsonify(dao.get_proposal(proposal_id)), 200

    @app.route('/internal/payments/confirm', methods=['POST'])
    def confirm_proposal():
        """Create the session for a proposal that has been paid for.

        Safe to repeat. A 404 or 409 means it cannot be booked, so payments refunds
        the student. After a 503, payments asks again.
        """
        data = request.get_json(silent=True)
        proposal_id = data.get("proposalId") if isinstance(data, dict) else None
        if not isinstance(proposal_id, str) or not proposal_id:
            return jsonify({"error": "proposalId is required"}), 400
        existing = dao.get_session(proposal_id)
        if existing:
            return jsonify(existing.to_dict()), 200
        proposal = dao.get_proposal(proposal_id)
        if proposal is None:
            return jsonify({"error": "Session request not found"}), 404

        if proposal["status"] == "open":
            try:
                unavailable = _who_is_unavailable(proposal["tutorId"], proposal["studentId"])
            except AccountsUnavailable as error:
                return _accounts_unavailable(error)
            started = datetime.fromisoformat(proposal["startTime"]) <= datetime.now(timezone.utc)
            if unavailable or started:
                dao.move_proposal(proposal_id, "failed", allowed=("open",))
                return jsonify({"error": "This session can no longer be booked."}), 409
        # "confirmed" without a session means an earlier attempt stopped here.
        if not dao.move_proposal(proposal_id, "confirmed", allowed=("open", "confirmed")):
            return jsonify({"error": "This offer is no longer open."}), 409

        session = Session({**proposal, "status": SessionStatus.BOOKED.value})
        dao.add_session(session, events_to_send(app.config, SESSION_BOOKED))
        return jsonify(dao.get_session(proposal_id).to_dict()), 201

    @app.route('/users/<user_id>/sessions', methods=['GET'])
    def list_for_user(user_id):
        """Every request this person made or received, with the session if it was booked."""
        proposals = dao.list_proposals(user_id)
        sessions = dao.get_sessions([proposal["id"] for proposal in proposals])
        return jsonify({"proposals": [
            {**proposal, "session": sessions[proposal["id"]].to_dict() if proposal["id"] in sessions else None}
            for proposal in proposals
        ]}), 200

    @app.route('/sessions/<session_id>', methods=['GET'])
    def get_session(session_id):
        session = dao.get_session(session_id)
        if session is None:
            return jsonify({"error": "Session not found"}), 404
        return jsonify(session.to_dict()), 200

    @app.route('/sessions/<session_id>/cancel', methods=['POST'])
    def cancel_session(session_id):
        """The tutor or student cancels before the session starts. After that they raise a dispute."""
        data = request.get_json(silent=True)
        user_id = data.get("userId") if isinstance(data, dict) else None
        session = dao.get_session(session_id)
        if session is None:
            return jsonify({"error": "Session not found"}), 404
        if not user_id or user_id not in (session.tutorId, session.studentId):
            return jsonify({"error": "You are not part of this session"}), 403
        now = datetime.now(timezone.utc)
        if session.status == SessionStatus.BOOKED and not _is_upcoming(session, now):
            return jsonify({"error": "The session has already started, so it cannot be cancelled."}), 409
        cancelled = dao.finish_session(
            session_id, SessionStatus.CANCELLED, events_to_send(app.config, SESSION_CANCELLED),
            cancelledBy="tutor" if user_id == session.tutorId else "student", cancelledAt=now.isoformat(),
        )
        session = dao.get_session(session_id)
        if not cancelled:
            return jsonify({"error": f"Session is already {session.status.value}"}), 409
        return jsonify(session.to_dict()), 200

    @app.route('/test/sessions/<session_id>/complete', methods=['POST'])
    def complete_early(session_id):
        """Test button: complete a booked session before its end time. Only in development."""
        if not app.config["DEV_MODE"]:
            return jsonify({"error": "Not found"}), 404
        data = request.get_json(silent=True)
        user_id = data.get("userId") if isinstance(data, dict) else None
        session = dao.get_session(session_id)
        if session is None:
            return jsonify({"error": "Session not found"}), 404
        if not user_id or user_id not in (session.tutorId, session.studentId):
            return jsonify({"error": "You are not part of this session"}), 403
        if not dao.finish_session(session_id, SessionStatus.COMPLETED, events_to_send(app.config, SESSION_COMPLETED)):
            return jsonify({"error": "Only a booked session can be completed."}), 409
        return jsonify(dao.get_session(session_id).to_dict()), 200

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
            if _is_upcoming(session, now):
                dao.finish_session(
                    session.id, SessionStatus.CANCELLED, events_to_send(app.config, SESSION_CANCELLED),
                    cancelledBy="admin", cancelledAt=now.isoformat(), cancelledForTicket=ticket_id,
                )
        return jsonify({"sessions": [session.to_dict() for session in dao.list_cancelled_for(ticket_id)]}), 200

    return app
