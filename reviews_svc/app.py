"""Reviews service: students and tutors review each other after a completed session (YGPT-74).

sessions_svc sends a signed `session.completed` event, which opens a review window for the
session's student and tutor (YGPT-119). While it is open, each of them can leave one review
of the other (YGPT-120 to YGPT-123). The dashboard signs every other request.

Both people are told when a window opens, and each person is told when they get a review,
through the dashboard, which passes them on to notification_svc. Each notification is saved first and sent straight after; one that
fails waits for the next event or review.
"""
import hashlib
import hmac
import os
import uuid
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request

from reviews_svc.moderation_client import ModerationClient, ModerationUnavailable
from reviews_svc.notifications_client import NotificationsClient, NotificationsUnavailable, day, session_when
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
# Reasons a person can give for reporting a review, the same as for messages.
REPORT_REASONS = ("harassment", "spam", "inappropriate", "other")
MAX_REPORT_DETAILS = 1000
# A low review, for the automatic checks: 1 or 2 stars.
LOW_RATING = 2
# The automatic checks, and who each one is about.
ALERT_KINDS = {"low_ratings": "revieweeId", "harsh_reviews": "reviewerId"}
# Who a review is about, by its direction, for their notification.
REVIEWEE_ROLE = {"student_to_tutor": "tutor", "tutor_to_student": "student"}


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


def positive_int(name, value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 0
    if number < 1:
        raise RuntimeError(f"{name} must be a whole number, 1 or more")
    return number


def review_text(review):
    """A review as text for admins: its stars and comment."""
    stars = "\u2605" * review["rating"] + "\u2606" * (5 - review["rating"])
    return f"{stars} {review['rating']} out of 5. " + (review.get("comment") or "No comment.")


def create_app(config=None, dao=None, moderation=None, notifications=None):
    app = Flask(__name__)
    app.config.from_mapping(
        EVENTS_SHARED_SECRET=os.environ.get("EVENTS_SHARED_SECRET"),
        DASHBOARD_SHARED_SECRET=os.environ.get("DASHBOARD_SHARED_SECRET"),
        MODERATION_SHARED_SECRET=os.environ.get("MODERATION_SHARED_SECRET"),
        MODERATION_API_URL=os.environ.get("MODERATION_API_URL"),
        # The dashboard, which passes notifications on to notification_svc, and the secret they
        # are signed with. Without both, none are sent.
        DASHBOARD_API_URL=os.environ.get("DASHBOARD_API_URL"),
        NOTIFICATIONS_SHARED_SECRET=os.environ.get("NOTIFICATIONS_SHARED_SECRET"),
        REVIEW_WINDOW_DAYS=os.environ.get("REVIEW_WINDOW_DAYS") or 14,
        # An automatic ticket is raised when someone gets, or gives, this many low reviews
        # within REVIEW_ALERT_DAYS. At most one of each kind per person in that time.
        REVIEW_ALERT_COUNT=os.environ.get("REVIEW_ALERT_COUNT") or 3,
        REVIEW_ALERT_DAYS=os.environ.get("REVIEW_ALERT_DAYS") or 30,
    )
    if config:
        app.config.update(config)
    window_length = timedelta(days=review_days(app.config["REVIEW_WINDOW_DAYS"]))
    alert_count = positive_int("REVIEW_ALERT_COUNT", app.config["REVIEW_ALERT_COUNT"])
    alert_window = timedelta(days=positive_int("REVIEW_ALERT_DAYS", app.config["REVIEW_ALERT_DAYS"]))
    moderation = moderation or ModerationClient(app.config["MODERATION_API_URL"],
                                                app.config["MODERATION_SHARED_SECRET"])
    notifications = notifications or NotificationsClient(app.config["DASHBOARD_API_URL"],
                                                         app.config["NOTIFICATIONS_SHARED_SECRET"])

    if dao is None:
        from reviews_svc.reviews_dao.MongoReviewsDAO import MongoReviewsDAO
        dao = MongoReviewsDAO()
        dao.connect_to_database()
        dao.setup_database()
    app.extensions["reviews_dao"] = dao

    @app.before_request
    def check_caller():
        """sessions_svc signs session events, moderation_svc /internal/ requests and the dashboard
        everything else."""
        if request.endpoint == "health":
            return None
        if request.path.startswith("/events/"):
            caller, secret = "Sessions", "EVENTS_SHARED_SECRET"
        elif request.path.startswith("/internal/"):
            caller, secret = "Moderation", "MODERATION_SHARED_SECRET"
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
        closes_at = timestamp(ended + window_length)
        opened = dao.open_window({
            "sessionId": session["id"],
            "studentId": session["studentId"],
            "tutorId": session["tutorId"],
            "moduleId": session.get("moduleId"),
            "sessionEndedAt": timestamp(ended),
            "openedAt": timestamp(now),
            "closesAt": closes_at,
        })
        if opened:
            when = session_when(session.get("startTime")) or session_when(timestamp(ended))
            for role in ("student", "tutor"):
                dao.queue_notification(f"review_requested:{session['id']}:{role}", "review_requested",
                                       session[f"{role}Id"], role,
                                       {"session_date": when.get("session_date"), "closes_on": day(closes_at)}, now)
        send_notifications()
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
        college_id = data.get("collegeId")
        if college_id is not None and not is_id(college_id):
            return jsonify({"error": "collegeId must be a college ID."}), 400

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
            "id": str(uuid.uuid4()),
            "sessionId": session_id,
            "moduleId": window.get("moduleId"),
            "reviewerId": reviewer_id,
            "revieweeId": window["tutorId" if role == "studentId" else "studentId"],
            "direction": DIRECTIONS[role],
            "rating": rating,
            "comment": comment,
            # The reviewer's college, so reports and automatic tickets go to its admins.
            "collegeId": college_id,
            "hidden": None,
            "createdAt": now,
            "updatedAt": now,
        }
        try:
            dao.add_review(review)
        except DuplicateReview:
            return jsonify({"error": "You have already reviewed this session."}), 409
        review.pop("_id", None)
        dao.queue_notification(f"review_received:{review['id']}", "review_received", review["revieweeId"],
                               REVIEWEE_ROLE[review["direction"]], {"rating": rating}, datetime.now(timezone.utc))
        if rating <= LOW_RATING:
            check_low_reviews(review)
        send_unsent_alerts()
        send_notifications()
        return jsonify({"review": review}), 201

    def check_low_reviews(review):
        """Raise an automatic ticket when someone gets, or gives, many low reviews (YGPT-89)."""
        now = datetime.now(timezone.utc)
        since = timestamp(now - alert_window)
        for kind, field in ALERT_KINDS.items():
            user_id = review[field]
            low = dao.low_reviews(field, user_id, LOW_RATING, since)
            if len(low) < alert_count or dao.alert_raised_since(user_id, kind, since):
                continue
            dao.add_alert({
                "id": str(uuid.uuid4()), "kind": kind, "userId": user_id,
                "collegeId": review.get("collegeId"),
                "count": len(low), "days": alert_window.days, "raisedAt": timestamp(now), "sent": False,
                "reviews": [{"rating": r["rating"], "comment": r.get("comment"), "createdAt": r["createdAt"],
                             "otherUserId": r["reviewerId" if field == "revieweeId" else "revieweeId"],
                             "text": review_text(r)} for r in low],
            })

    def send_unsent_alerts():
        """Send automatic alerts moderation hasn't accepted yet. One that fails is tried again
        after the next review."""
        for alert in dao.unsent_alerts():
            try:
                status, _ = moderation.post("/internal/review-alerts", {
                    key: alert[key] for key in ("id", "kind", "userId", "collegeId", "count", "days", "reviews")})
            except ModerationUnavailable as error:
                app.logger.warning("Review alert %s not sent (%s)", alert["id"], error)
                return
            if status in (200, 201):
                dao.mark_alert_sent(alert["id"])
            else:
                app.logger.warning("moderation_svc refused review alert %s with %s", alert["id"], status)

    def send_notifications():
        """Send saved notifications, oldest first. If notification_svc is down, the rest wait.
        If it isn't set up, they are dropped, so none pile up to be sent later."""
        for note in dao.list_pending_notifications(datetime.now(timezone.utc)):
            if not notifications.configured:
                dao.notification_done(note["key"], "not_sent")
                continue
            try:
                sent = notifications.send(note["key"], note["kind"], note["recipientId"], note["role"],
                                          {k: v for k, v in note["payload"].items() if v is not None},
                                          retry=note.get("attempts", 0) > 0)
            except NotificationsUnavailable as error:
                dao.notification_failed(note["key"])
                app.logger.warning("Notification %s not sent (%s)", note["key"], error)
                return
            if not sent:
                app.logger.warning("notification_svc refused notification %s", note["key"])
            dao.notification_done(note["key"], "sent" if sent else "refused")

    @app.route("/reviews/<review_id>/report", methods=["POST"])
    def report_review(review_id):
        """Report a review to admins. The dashboard says who is reporting."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Invalid JSON"}), 400
        reporter_id, reason = data.get("reporterId"), data.get("reason")
        details = data.get("details")
        if not is_id(reporter_id):
            return jsonify({"error": "Sign in to report a review."}), 400
        if reason not in REPORT_REASONS:
            return jsonify({"error": "Choose why you are reporting this review."}), 400
        if details is not None and not isinstance(details, str):
            return jsonify({"error": "The details must be text."}), 400
        details = (details or "").strip()
        if len(details) > MAX_REPORT_DETAILS:
            return jsonify({"error": f"Keep the details to {MAX_REPORT_DETAILS} characters. It has {len(details)}."}), 400
        review = dao.get_review(review_id)
        if review is None or review.get("hidden"):
            return jsonify({"error": "This review is no longer shown."}), 404
        if review["reviewerId"] == reporter_id:
            return jsonify({"error": "You can't report your own review."}), 400
        try:
            status, body = moderation.post("/internal/reports", {
                "source": "review", "targetId": review_id, "reason": reason, "details": details,
                "reporterId": reporter_id, "reporterUsername": data.get("reporterUsername") or None,
                "reportedUserId": review["reviewerId"],
                "collegeId": review.get("collegeId") or data.get("collegeId") or None,
                "content": {"text": review_text(review), "fileName": None, "sentAt": review["createdAt"]},
            })
        except ModerationUnavailable as error:
            app.logger.warning("Review report not sent (%s)", error)
            return jsonify({"error": "Reports can't be sent right now. Try again soon."}), 502
        if status == 201:
            return jsonify({"reported": True}), 201
        if status in (409, 429):
            return jsonify({"error": body.get("error") or "This report was not sent."}), status
        app.logger.warning("moderation_svc refused a review report with %s", status)
        return jsonify({"error": "Reports can't be sent right now. Try again soon."}), 502

    @app.route("/internal/reviews/<review_id>/hide", methods=["POST"])
    def hide_review(review_id):
        """An admin hides a review when resolving its ticket. It stays stored, but leaves the
        lists and averages. Hiding it again changes nothing."""
        data = request.get_json(silent=True)
        ticket_id = data.get("ticketId") if isinstance(data, dict) else None
        if not is_id(ticket_id):
            return jsonify({"error": "ticketId is required"}), 400
        if dao.get_review(review_id) is None:
            return jsonify({"error": "Review not found"}), 404
        dao.hide_review(review_id, {"at": timestamp(datetime.now(timezone.utc)), "ticketId": ticket_id})
        return jsonify({"hidden": True}), 200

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
