"""Reviews service: students and tutors review each other after a completed session (YGPT-74).

sessions_svc sends a signed `session.completed` event, which opens a review window for the
session's student and tutor (YGPT-119). The review API builds on these windows.
"""
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request

SESSION_COMPLETED = "session.completed"
# Who takes part in a session, and so who can review it.
PARTICIPANTS = ("studentId", "tutorId")


def timestamp(when):
    """UTC times in one format, so the strings compare in time order."""
    return when.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def review_days(value):
    """How many days after a session its review window stays open."""
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = 0
    if days < 1:
        raise RuntimeError("REVIEW_WINDOW_DAYS must be a whole number of days, 1 or more")
    return days


def session_end(session, now):
    """When the session ended, or now if its end time can't be read."""
    try:
        end = datetime.fromisoformat(session.get("endTime"))
    except (TypeError, ValueError, OverflowError):
        return now
    return end if end.tzinfo else now


def create_app(config=None, dao=None):
    app = Flask(__name__)
    app.config.from_mapping(
        EVENTS_SHARED_SECRET=os.environ.get("EVENTS_SHARED_SECRET"),
        REVIEW_WINDOW_DAYS=os.environ.get("REVIEW_WINDOW_DAYS") or 14,
    )
    if config:
        app.config.update(config)
    window_length = timedelta(days=review_days(app.config["REVIEW_WINDOW_DAYS"]))

    if dao is None:
        from reviews_svc.reviews_dao.MongoReviewsDAO import MongoReviewsDAO
        dao = MongoReviewsDAO()
        dao.connect_to_database()
        dao.setup_database()
    app.extensions["reviews_dao"] = dao

    @app.route("/health", methods=["GET"])
    def health():
        return jsonify({"status": "healthy"}), 200

    def _signed_by_sessions():
        """Whether sessions_svc signed this request body with the secret we share with it."""
        secret = app.config["EVENTS_SHARED_SECRET"]
        signature = request.headers.get("X-Sessions-Signature")
        if not secret or not signature:
            return False
        expected = hmac.new(secret.encode(), request.get_data(cache=True), hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature.encode(), expected.encode())

    @app.route("/events/sessions", methods=["POST"])
    def session_event():
        if not _signed_by_sessions():
            return jsonify({"error": "Unauthorized"}), 401

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Invalid JSON"}), 400
        event, session = data.get("event"), data.get("session")
        if event != SESSION_COMPLETED:
            return jsonify({"error": "Unknown event"}), 400
        if not isinstance(session, dict) or not all(
                isinstance(session.get(field), str) and session[field] for field in ("id", *PARTICIPANTS)):
            return jsonify({"error": "Session details are missing"}), 400

        now = datetime.now(timezone.utc)
        ended = session_end(session, now)
        opened = dao.open_window({
            "sessionId": session["id"],
            "studentId": session["studentId"],
            "tutorId": session["tutorId"],
            "moduleId": session.get("moduleId"),
            "sessionEndedAt": timestamp(ended),
            "openedAt": timestamp(now),
            "closesAt": timestamp(ended + window_length),
        })
        return jsonify({"received": True, "opened": opened}), 200

    return app
