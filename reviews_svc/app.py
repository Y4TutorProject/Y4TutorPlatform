"""Reviews service: students and tutors review each other after a completed session (YGPT-74).

sessions_svc sends a signed `session.completed` event, which opens a review window for the
session's student and tutor (YGPT-119). While it is open, each of them can leave one review
of the other (YGPT-120 to YGPT-123). The dashboard signs every other request.
"""
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request

from reviews_svc.reviews_dao.MongoReviewsDAO import DuplicateReview

SESSION_COMPLETED = "session.completed"
# Who takes part in a session, and so who can review it.
PARTICIPANTS = ("studentId", "tutorId")
# Which way a review goes, by the reviewer's part in the session.
DIRECTIONS = {"studentId": "student_to_tutor", "tutorId": "tutor_to_student"}
# The reviews about someone in one of their roles: a tutor is reviewed by students.
ABOUT_ROLE = {"tutor": "student_to_tutor", "student": "tutor_to_student"}
MAX_COMMENT = 1000
MAX_LISTED = 100
# The most people one ratings request can ask about, such as the tutors for one module.
MAX_RATINGS = 200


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


def is_id(value):
    return isinstance(value, str) and bool(value.strip())


def _signed(secret, signature):
    """Whether the request body was signed with this secret."""
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), request.get_data(cache=True), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature.encode(), expected.encode())


def create_app(config=None, dao=None):
    app = Flask(__name__)
    app.config.from_mapping(
        EVENTS_SHARED_SECRET=os.environ.get("EVENTS_SHARED_SECRET"),
        DASHBOARD_SHARED_SECRET=os.environ.get("DASHBOARD_SHARED_SECRET"),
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

    @app.before_request
    def check_caller():
        """sessions_svc signs session events and the dashboard signs everything else."""
        if request.endpoint == "health":
            return None
        if request.path.startswith("/events/"):
            caller, secret = "Sessions", "EVENTS_SHARED_SECRET"
        else:
            caller, secret = "Dashboard", "DASHBOARD_SHARED_SECRET"
        if not _signed(app.config[secret], request.headers.get(f"X-{caller}-Signature")):
            return jsonify({"error": "Unauthorized"}), 401
        return None

    @app.route("/health", methods=["GET"])
    def health():
        return jsonify({"status": "healthy"}), 200

    @app.route("/events/sessions", methods=["POST"])
    def session_event():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Invalid JSON"}), 400
        event, session = data.get("event"), data.get("session")
        if event != SESSION_COMPLETED:
            return jsonify({"error": "Unknown event"}), 400
        if not isinstance(session, dict) or not all(is_id(session.get(field)) for field in ("id", *PARTICIPANTS)):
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

    @app.route("/reviews", methods=["POST"])
    def create_review():
        """Save one person's review of the other person in a completed session."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Invalid JSON"}), 400
        session_id, reviewer_id = data.get("sessionId"), data.get("reviewerId")
        rating, comment = data.get("rating"), data.get("comment")
        if not is_id(session_id) or not is_id(reviewer_id):
            return jsonify({"error": "Choose the session to review."}), 400
        if type(rating) is not int or not 1 <= rating <= 5:
            return jsonify({"error": "Choose a rating from 1 to 5 stars."}), 400
        if comment is not None and not isinstance(comment, str):
            return jsonify({"error": "The comment must be text."}), 400
        comment = (comment or "").strip() or None
        if comment and len(comment) > MAX_COMMENT:
            return jsonify({"error": f"Keep the comment to {MAX_COMMENT} characters. "
                                     f"It has {len(comment)}."}), 400

        window = dao.get_window(session_id)
        if window is None:
            return jsonify({"error": "Only completed sessions can be reviewed."}), 404
        role = next((field for field in PARTICIPANTS if window[field] == reviewer_id), None)
        if role is None:
            return jsonify({"error": "Only the student and tutor in a session can review it."}), 403
        now = timestamp(datetime.now(timezone.utc))
        if now >= window["closesAt"]:
            return jsonify({"error": f"Reviews for this session closed on {window['closesAt'][:10]}."}), 409

        review = {
            "sessionId": session_id,
            "moduleId": window.get("moduleId"),
            "reviewerId": reviewer_id,
            "revieweeId": window["tutorId" if role == "studentId" else "studentId"],
            "direction": DIRECTIONS[role],
            "rating": rating,
            "comment": comment,
            "createdAt": now,
            "updatedAt": now,
        }
        try:
            dao.add_review(review)
        except DuplicateReview:
            return jsonify({"error": "You have already reviewed this session."}), 409
        review.pop("_id", None)
        return jsonify({"review": review}), 201

    @app.route("/users/<user_id>/reviews", methods=["GET"])
    def reviews_about(user_id):
        """Reviews about someone as a tutor or as a student, newest first, with their average."""
        direction = ABOUT_ROLE.get(request.args.get("as", "tutor"))
        if direction is None:
            return jsonify({"error": "Choose tutor or student."}), 400
        return jsonify({
            "reviews": dao.reviews_about(user_id, direction, MAX_LISTED),
            "summary": dao.rating_summary(user_id, direction),
        }), 200

    @app.route("/ratings", methods=["POST"])
    def ratings():
        """Average ratings for several people in one role, such as every tutor for a module."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Invalid JSON"}), 400
        direction = ABOUT_ROLE.get(data.get("as"))
        user_ids = data.get("userIds")
        if direction is None:
            return jsonify({"error": "Choose tutor or student."}), 400
        if not isinstance(user_ids, list) or not all(is_id(user_id) for user_id in user_ids):
            return jsonify({"error": "userIds must be a list of user IDs."}), 400
        if len(user_ids) > MAX_RATINGS:
            return jsonify({"error": f"Ask for at most {MAX_RATINGS} people at once."}), 400
        return jsonify({"ratings": dao.rating_summaries(dict.fromkeys(user_ids), direction)}), 200

    @app.route("/users/<user_id>/review-windows", methods=["GET"])
    def open_windows(user_id):
        """Completed sessions this person can still review, the soonest to close first."""
        now = timestamp(datetime.now(timezone.utc))
        windows = []
        for window in dao.open_windows_for(user_id, now):
            role = "student" if window["studentId"] == user_id else "tutor"
            windows.append({
                "sessionId": window["sessionId"],
                "moduleId": window.get("moduleId"),
                "role": role,
                "otherUserId": window["tutorId" if role == "student" else "studentId"],
                "sessionEndedAt": window["sessionEndedAt"],
                "closesAt": window["closesAt"],
            })
        return jsonify({"windows": windows}), 200

    return app
