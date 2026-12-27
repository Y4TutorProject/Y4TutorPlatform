import hashlib
import hmac
import os
import uuid
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request

from sessions_svc.accounts_client import AccountsUnavailable, get_restrictions
from sessions_svc.events_client import (
    SESSION_BOOKED, SESSION_CANCELLED, SESSION_COMPLETED, SESSION_REPRICED, events_to_send,
)
from sessions_svc.models.Session import Session
from sessions_svc.objects.SessionStatus import SessionStatus

PROPOSAL_TEXT_FIELDS = ["tutorId", "studentId", "moduleId", "moduleName"]
MIN_PRICE = 50  # cents; Stripe refuses less
MAX_PRICE = 100_000
MAX_LENGTH = timedelta(hours=8)
# How long before a held session its tutor is told not to attend.
PENDING_CHANGE_NOTICE = timedelta(hours=72)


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
        def with_session(proposal):
            session = sessions.get(proposal["id"])
            if session is None:
                return {**proposal, "session": None}
            # A rescheduled session has new times and maybe a new price, which replace the ones first asked for.
            return {**proposal, "startTime": session.startTime, "endTime": session.endTime, "price": session.price,
                    "session": session.to_dict()}
        return jsonify({"proposals": [with_session(proposal) for proposal in proposals]}), 200

    @app.route('/sessions/<session_id>', methods=['GET'])
    def get_session(session_id):
        session = dao.get_session(session_id)
        if session is None:
            return jsonify({"error": "Session not found"}), 404
        return jsonify(session.to_dict()), 200

    def _session_for(session_id):
        """(data, session, user_id, error) for a request from one of the session's two people."""
        data = request.get_json(silent=True)
        data = data if isinstance(data, dict) else {}
        user_id = data.get("userId")
        session = dao.get_session(session_id)
        if session is None:
            return data, None, None, (jsonify({"error": "Session not found"}), 404)
        if not user_id or user_id not in (session.tutorId, session.studentId):
            return data, None, None, (jsonify({"error": "You are not part of this session"}), 403)
        return data, session, user_id, None

    def _cancel(session, by, now, **details):
        """Cancel a session. A student who asked to reschedule instead is refunded as if they cancelled then."""
        move = session.reschedule or {}
        notice = move.get("cancelAskedAt") if by == "student" and move.get("insteadOfCancelling") else None
        return dao.finish_session(
            session.id, SessionStatus.CANCELLED, events_to_send(app.config, SESSION_CANCELLED),
            cancelledBy=by, cancelledAt=now.isoformat(), cancelNoticeFrom=notice or now.isoformat(),
            reschedule=None, **{"cancelledAfterReview": False, **details})

    def _moved(proposal, price=None):
        """The changes that move a session to a proposal, at a new price if one is given."""
        changes = {"startTime": proposal["startTime"], "endTime": proposal["endTime"], "hold": None, "reschedule": None}
        return {**changes, "price": price} if price is not None else changes

    def _waiting_on(proposal):
        """Who answers a proposal: the tutor, or the student once the tutor proposes or sets a price."""
        return "student" if proposal["proposedBy"] == "tutor" or proposal.get("tutorAccepted") else "tutor"

    def _choosing(session):
        """Whether the student is choosing what happens to this session after their account review."""
        return bool(session.hold and session.hold.get("status") == "choose")

    @app.route('/sessions/<session_id>/cancel', methods=['POST'])
    def cancel_session(session_id):
        """The tutor or student cancels before the session starts. After that they raise a dispute.

        A student choosing after their account review can cancel even if the time has passed. They
        are refunded in full, without the tutor being asked.
        """
        _, session, user_id, error = _session_for(session_id)
        if error:
            return error
        now = datetime.now(timezone.utc)
        after_review = _choosing(session) and user_id == session.studentId
        if session.status == SessionStatus.BOOKED and not _is_upcoming(session, now) and not after_review:
            return jsonify({"error": "The session has already started, so it cannot be cancelled."}), 409
        by = "tutor" if user_id == session.tutorId else "student"
        cancelled = _cancel(session, by, now, cancelledAfterReview=after_review)
        session = dao.get_session(session_id)
        if not cancelled:
            return jsonify({"error": f"Session is already {session.status.value}"}), 409
        return jsonify(session.to_dict()), 200

    @app.route('/sessions/<session_id>/continue', methods=['POST'])
    def continue_session(session_id):
        """After their account review, the student goes ahead with the session at its planned time."""
        _, session, user_id, error = _session_for(session_id)
        if error:
            return error
        if user_id != session.studentId:
            return jsonify({"error": "Only the student chooses this."}), 403
        if not _is_upcoming(session, datetime.now(timezone.utc)):
            return jsonify({"error": "The planned time has passed. Reschedule or cancel it instead."}), 409
        if not dao.clear_hold(session_id):
            return jsonify({"error": "This session is not waiting for your choice."}), 409
        return jsonify(dao.get_session(session_id).to_dict()), 200

    @app.route('/sessions/<session_id>/reschedule', methods=['POST'])
    def propose_new_time(session_id):
        """Either person asks to move a booked session. Asking again, or the other person asking, replaces it."""
        data, session, user_id, error = _session_for(session_id)
        if error:
            return error
        now = datetime.now(timezone.utc)
        if session.status != SessionStatus.BOOKED:
            return jsonify({"error": f"Session is already {session.status.value}"}), 409
        if session.hold and session.hold.get("status") == "held":
            return jsonify({"error": "This session is on hold while an account is reviewed."}), 409
        if not _is_upcoming(session, now) and not _choosing(session):
            return jsonify({"error": "The session has already started, so it cannot be moved."}), 409
        start, end = _utc_time(data.get("startTime")), _utc_time(data.get("endTime"))
        if not start or not end:
            return jsonify({"error": "A start and end time are required."}), 400
        if datetime.fromisoformat(start) <= now:
            return jsonify({"error": "The new time must be in the future."}), 400
        if not timedelta(0) < datetime.fromisoformat(end) - datetime.fromisoformat(start) <= MAX_LENGTH:
            return jsonify({"error": "The session must end after it starts, and last 8 hours at most."}), 400
        if (start, end) == (session.startTime, session.endTime):
            return jsonify({"error": "That is the time it is already booked for."}), 400
        who = "tutor" if user_id == session.tutorId else "student"
        instead = data.get("insteadOfCancelling", False)
        if not isinstance(instead, bool) or (instead and who != "student"):
            return jsonify({"error": "Only the student can reschedule instead of cancelling."}), 400
        price = data.get("price")
        if price is not None and (who != "tutor" or type(price) is not int or not MIN_PRICE <= price <= MAX_PRICE):
            return jsonify({"error": "Only the tutor sets a new price, from €0.50 to €1,000."}), 400
        earlier = session.reschedule or {}
        # A counter-proposal keeps the student's wish to cancel, and when they first asked.
        instead = instead or bool(earlier.get("insteadOfCancelling"))
        proposal = {"proposedBy": who, "startTime": start, "endTime": end, "at": now.isoformat(),
                    "insteadOfCancelling": instead,
                    "cancelAskedAt": (earlier.get("cancelAskedAt") or now.isoformat()) if instead else None,
                    "price": price if price != session.price else None, "tutorAccepted": False}
        if not dao.propose_time(session_id, proposal):
            return jsonify({"error": "This session can no longer be moved."}), 409
        return jsonify(dao.get_session(session_id).to_dict()), 200

    @app.route('/sessions/<session_id>/reschedule/answer', methods=['POST'])
    def answer_new_time(session_id):
        """The other person accepts the new time, or declines it. The person who asked can take it back.

        A tutor accepting can set a new price, which the student then answers. A student accepting a
        higher price pays for it first, through payments. A tutor declining a reschedule the student
        asked for instead of cancelling cancels the session, as the student asked to.
        """
        data, session, user_id, error = _session_for(session_id)
        if error:
            return error
        accept = data.get("accept")
        if not isinstance(accept, bool):
            return jsonify({"error": "accept must be true or false"}), 400
        proposal = session.reschedule
        if proposal is None or session.status != SessionStatus.BOOKED:
            return jsonify({"error": "No new time is waiting for an answer."}), 409
        who = "tutor" if user_id == session.tutorId else "student"
        now = datetime.now(timezone.utc)
        if who != _waiting_on(proposal):
            if accept:
                return jsonify({"error": "The other person needs to accept the new time."}), 403
            changes = {"reschedule": None}  # taking it back
        elif accept and datetime.fromisoformat(proposal["startTime"]) <= now:
            return jsonify({"error": "That time has passed. Ask for another."}), 409
        elif who == "tutor" and accept:
            price = data.get("price")
            if price is not None and (type(price) is not int or not MIN_PRICE <= price <= MAX_PRICE):
                return jsonify({"error": "The price must be between €0.50 and €1,000."}), 400
            if price is None or price == session.price:
                changes = _moved(proposal)
            else:  # the student answers the new price
                changes = {"reschedule.price": price, "reschedule.tutorAccepted": True}
        elif who == "tutor":
            if proposal.get("insteadOfCancelling"):
                if not _cancel(session, "student", now):
                    return jsonify({"error": "The new time has just changed. Open it again."}), 409
                return jsonify(dao.get_session(session_id).to_dict()), 200
            changes = {"reschedule": None}
        elif accept:
            price = proposal.get("price")
            if price is not None and price > session.price:
                return jsonify({"error": "Pay the new price to accept it."}), 409
            changes = _moved(proposal, price)
            if price is not None:  # lower, so payments refunds the difference
                if not dao.change_proposal(session_id, proposal, changes, events_to_send(app.config, SESSION_REPRICED)):
                    return jsonify({"error": "The new time has just changed. Open it again."}), 409
                return jsonify(dao.get_session(session_id).to_dict()), 200
        else:
            changes = {"reschedule": None}  # the student keeps the original booking, or cancels it themselves
        if not dao.change_proposal(session_id, proposal, changes):
            return jsonify({"error": "The new time has just changed. Open it again."}), 409
        return jsonify(dao.get_session(session_id).to_dict()), 200

    @app.route('/internal/payments/reschedule-paid', methods=['POST'])
    def reschedule_paid():
        """Payments has taken the higher price for a reschedule, so the session moves.

        Safe to repeat. A 409 means it can no longer move, so payments refunds the new payment.
        """
        data = request.get_json(silent=True)
        data = data if isinstance(data, dict) else {}
        session = dao.get_session(data.get("sessionId")) if isinstance(data.get("sessionId"), str) else None
        at, price = data.get("at"), data.get("price")
        if session is None or not isinstance(at, str) or type(price) is not int:
            return jsonify({"error": "sessionId, at and price are required"}), 400
        if session.lastRepricedAt == at:
            return jsonify(session.to_dict()), 200
        proposal = session.reschedule or {}
        ready = (session.status == SessionStatus.BOOKED and proposal.get("at") == at and proposal.get("tutorAccepted")
                 and proposal.get("price") == price
                 and datetime.fromisoformat(proposal["startTime"]) > datetime.now(timezone.utc))
        if not ready or not dao.change_proposal(session.id, proposal, {**_moved(proposal, price), "lastRepricedAt": at}):
            return jsonify({"error": "This new time can no longer be booked."}), 409
        return jsonify(dao.get_session(session.id).to_dict()), 200

    @app.route('/internal/hold-upcoming', methods=['POST'])
    def hold_upcoming():
        """Moderation holds a student's upcoming sessions while their account is reviewed. Safe to repeat."""
        data = request.get_json(silent=True)
        user_id, ticket_id = (data.get("userId"), data.get("ticketId")) if isinstance(data, dict) else (None, None)
        if not all(isinstance(value, str) and value for value in (user_id, ticket_id)):
            return jsonify({"error": "userId and ticketId are required"}), 400
        dao.hold_upcoming(user_id, ticket_id, datetime.now(timezone.utc).replace(microsecond=0).isoformat())
        return jsonify({"sessions": [session.to_dict() for session in dao.list_held(user_id)]}), 200

    @app.route('/internal/release-holds', methods=['POST'])
    def release_holds():
        """The student was let back in. They are asked what to do with each held session."""
        data = request.get_json(silent=True)
        user_id = data.get("userId") if isinstance(data, dict) else None
        if not isinstance(user_id, str) or not user_id:
            return jsonify({"error": "userId is required"}), 400
        dao.release_holds(user_id, datetime.now(timezone.utc).replace(microsecond=0).isoformat())
        return jsonify({"sessions": [session.to_dict() for session in dao.list_held(user_id)]}), 200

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
            # Held sessions are cancelled even if their time has passed, as they never took place.
            if _is_upcoming(session, now) or session.hold:
                dao.finish_session(
                    session.id, SessionStatus.CANCELLED, events_to_send(app.config, SESSION_CANCELLED),
                    cancelledBy="admin", cancelledAt=now.isoformat(), cancelledForTicket=ticket_id, reschedule=None,
                )
        return jsonify({"sessions": [session.to_dict() for session in dao.list_cancelled_for(ticket_id)]}), 200

    return app
