import hashlib
import hmac
import os
import uuid
from datetime import datetime, timedelta, timezone

from flask import Flask, jsonify, request
from pymongo.errors import DuplicateKeyError

from moderation_svc.help_tickets import register_help_ticket_routes
from moderation_svc.models.Report import Report
from moderation_svc.objects.ReportReason import AUTOMATIC_REASONS, PERSON_REASONS, ReportReason
from moderation_svc.objects.ReportSource import ReportSource
from moderation_svc.objects.ReportStatus import ReportStatus
from moderation_svc.sanctions import register_sanction_routes
from moderation_svc.payments_client import PaymentsClient
from moderation_svc.sessions_client import SessionsClient
from moderation_svc.accounts_client import AccountsClient
from moderation_svc.reviews_client import ReviewsClient
from moderation_svc.tickets import add_report_to_ticket, register_ticket_routes
from moderation_svc.users_auth import AuthenticationError, UsersAuthClient, admin_college

REQUIRED_FIELDS = ["source", "reporterId", "reportedUserId", "targetId", "reason"]
MAX_DETAILS_LENGTH = 1000
MAX_CONTENT_TEXT_LENGTH = 5000  # the longest message messaging accepts
MAX_FILE_NAME_LENGTH = 255
REPORT_LIMIT_WINDOW = timedelta(hours=1)
MAX_USERNAME_LENGTH = 50
# Who files automatic review alerts, shown to admins as the reporter.
REVIEWS_REPORTER_ID = "reviews_svc"
REVIEWS_REPORTER_NAME = "Automatic review check"
MAX_ALERT_REVIEWS = 20


def _content_from_request(content, required):
    """Validate the copy of the reported message, or return an error message."""
    if content is None:
        return None, ("content is required for message reports" if required else None)
    if not isinstance(content, dict):
        return None, "content must be an object"
    text, file_name, sent_at = content.get("text"), content.get("fileName"), content.get("sentAt")
    if not isinstance(text, str) or not isinstance(sent_at, str) or not sent_at:
        return None, "content needs text and sentAt"
    if file_name is not None and not isinstance(file_name, str):
        return None, "content.fileName must be a string"
    if len(text) > MAX_CONTENT_TEXT_LENGTH or len(file_name or "") > MAX_FILE_NAME_LENGTH:
        return None, "content is too long"
    if not text and not file_name:
        return None, "content needs text or a fileName"
    return {"text": text, "fileName": file_name or None, "sentAt": sent_at}, None


def create_app(config=None, dao=None, auth_client=None, sessions_client=None, payments_client=None,
               accounts_client=None, reviews_client=None):
    """Create the moderation API. Tickets are added in YGPT-78."""
    app = Flask(__name__)
    app.config.from_mapping(
        MODERATION_SHARED_SECRET=os.environ.get("MODERATION_SHARED_SECRET"),
        # Check sessions through the gateway, like college_svc, so the users
        # service sees the same address the browser signed in from.
        USERS_API_URL=os.environ.get("USERS_API_URL", "http://gateway/api/users"),
        # For cancelling sessions after a ban or tutor removal.
        SESSIONS_API_URL=os.environ.get("SESSIONS_API_URL"),
        # The users service directly, with its service token, to put an account under review.
        USERS_INTERNAL_URL=os.environ.get("USERS_INTERNAL_URL"),
        COLLEGE_SYNC_TOKEN=os.environ.get("COLLEGE_SYNC_TOKEN"),
        PAYMENTS_API_URL=os.environ.get("PAYMENTS_API_URL"),
        # For hiding a reported review when its ticket is resolved.
        REVIEWS_API_URL=os.environ.get("REVIEWS_API_URL"),
        # Most reports one person can file in an hour.
        MODERATION_REPORT_LIMIT=int(os.environ.get("MODERATION_REPORT_LIMIT", "10")),
    )
    if config:
        app.config.update(config)

    # Tests pass in a dao backed by mongomock; otherwise connect to the real database.
    if dao is None:
        from moderation_svc.moderation_dao.MongoModerationDAO import MongoModerationDAO
        dao = MongoModerationDAO()
        dao.connect_to_database()
        dao.setup_database()
    app.extensions["moderation_dao"] = dao
    auth = auth_client or UsersAuthClient(app.config["USERS_API_URL"])
    sessions = sessions_client or SessionsClient(app.config["SESSIONS_API_URL"], app.config["MODERATION_SHARED_SECRET"])

    def _internal_request_is_trusted():
        """Messaging and reviews sign the request body, like the dashboard does for sessions."""
        secret = app.config["MODERATION_SHARED_SECRET"]
        signature = request.headers.get("X-Moderation-Signature")
        if not secret or not signature:
            return False
        digest = hmac.new(
            secret.encode("utf-8"), request.get_data(cache=True), hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(signature, digest)

    @app.before_request
    def require_internal_signature():
        if request.path.startswith("/internal/") and not _internal_request_is_trusted():
            return jsonify({"error": "Unauthorized"}), 401
        return None

    @app.route('/health', methods=['GET'])
    def health():
        return jsonify({'status': 'healthy'}), 200

    def _report_from_request(data):
        """Validate a filed report and build it, or return an error message."""
        missing = [field for field in REQUIRED_FIELDS if not isinstance(data.get(field), str) or not data[field].strip()]
        if missing:
            return None, f"Missing fields: {', '.join(missing)}"
        try:
            source = ReportSource(data["source"])
        except ValueError:
            return None, f"source must be one of: {', '.join(s.value for s in ReportSource)}"
        try:
            reason = ReportReason(data["reason"])
        except ValueError:
            reason = None
        if reason not in PERSON_REASONS:
            return None, f"reason must be one of: {', '.join(r.value for r in PERSON_REASONS)}"
        if data["reporterId"] == data["reportedUserId"]:
            return None, "reporterId and reportedUserId must be different"
        if source == ReportSource.MESSAGE and not isinstance(data.get("chatId"), str):
            return None, "chatId is required for message reports"
        for field in ("collegeId", "chatId", "details", "reporterUsername", "reportedUsername"):
            if data.get(field) is not None and not isinstance(data[field], str):
                return None, f"{field} must be a string"
        for field in ("reporterUsername", "reportedUsername"):
            if len(data.get(field) or "") > MAX_USERNAME_LENGTH:
                return None, f"{field} is too long"
        details = (data.get("details") or "").strip()
        if len(details) > MAX_DETAILS_LENGTH:
            return None, f"details must be {MAX_DETAILS_LENGTH} characters or fewer"
        content, error = _content_from_request(data.get("content"), required=source == ReportSource.MESSAGE)
        if error:
            return None, error

        return Report({
            "id": str(uuid.uuid4()),
            "source": source.value,
            "reporterId": data["reporterId"],
            "reportedUserId": data["reportedUserId"],
            # Names are only for showing admins who is involved; IDs are what count.
            "reporterUsername": data.get("reporterUsername") or None,
            "reportedUsername": data.get("reportedUsername") or None,
            "collegeId": data.get("collegeId") or None,
            "targetId": data["targetId"],
            "chatId": data.get("chatId") if source == ReportSource.MESSAGE else None,
            "reason": reason.value,
            "details": details,
            "content": content,
            "status": ReportStatus.OPEN.value,
            "createdAt": datetime.now(timezone.utc).isoformat(),
        }), None

    @app.route('/internal/reports', methods=['POST'])
    def file_report():
        """File a report from messaging or reviews. The caller has already checked who the reporter is."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Expected a JSON object"}), 400
        report, error = _report_from_request(data)
        if error:
            return jsonify({"error": error}), 400

        # Checked before the limit, so reporting the same thing again says why it failed.
        if dao.has_open_report(report.reporterId, report.source.value, report.targetId):
            return jsonify({"error": "You have already reported this"}), 409
        since = (datetime.now(timezone.utc) - REPORT_LIMIT_WINDOW).isoformat()
        if dao.count_reports_since(report.reporterId, since) >= app.config["MODERATION_REPORT_LIMIT"]:
            return jsonify({"error": "You have sent too many reports. Try again later."}), 429
        try:
            dao.add_report(report)
        except DuplicateKeyError:
            return jsonify({"error": "You have already reported this"}), 409
        ticket_id = add_report_to_ticket(dao, report)
        # Leave the message copy out of the response; only admins should read it (YGPT-102).
        filed = {key: value for key, value in report.to_dict().items() if key != "content"}
        return jsonify({**filed, "ticketId": ticket_id}), 201

    @app.route('/internal/review-alerts', methods=['POST'])
    def review_alert():
        """reviews_svc found someone who got, or gave, many low reviews. It becomes a report on a
        ticket about that person, joined to their active ticket of the same kind if there is one."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Expected a JSON object"}), 400
        try:
            reason = ReportReason(data.get("kind"))
        except ValueError:
            reason = None
        user_id, reviews = data.get("userId"), data.get("reviews")
        count, days = data.get("count"), data.get("days")
        if reason not in AUTOMATIC_REASONS:
            return jsonify({"error": f"kind must be one of: {', '.join(r.value for r in AUTOMATIC_REASONS)}"}), 400
        if not isinstance(user_id, str) or not user_id.strip():
            return jsonify({"error": "userId is required"}), 400
        if type(count) is not int or type(days) is not int or count < 1 or days < 1:
            return jsonify({"error": "count and days must be whole numbers"}), 400
        if not isinstance(reviews, list) or not reviews or not all(
                isinstance(r, dict) and isinstance(r.get("text"), str) and isinstance(r.get("createdAt"), str)
                for r in reviews):
            return jsonify({"error": "reviews must list the reviews, each with text and createdAt"}), 400
        college_id = data.get("collegeId")
        if college_id is not None and not isinstance(college_id, str):
            return jsonify({"error": "collegeId must be a string"}), 400

        verb = AUTOMATIC_REASONS[reason]
        details = (f"This person {verb} {count} reviews of 1 or 2 stars in the last {days} days. "
                   "The reviews are below, newest first.")
        lines = [f"{r['createdAt'][:10]}: {r['text']}" for r in reviews[:MAX_ALERT_REVIEWS]]
        text = "\n".join(lines)[:MAX_CONTENT_TEXT_LENGTH]
        report = Report({
            "id": str(uuid.uuid4()),
            "source": ReportSource.REVIEW.value,
            "reporterId": REVIEWS_REPORTER_ID,
            "reportedUserId": user_id,
            "reporterUsername": REVIEWS_REPORTER_NAME,
            "reportedUsername": None,
            "collegeId": college_id or None,
            # One ticket per person and kind, so later alerts join it while it is active.
            "targetId": f"{reason.value}:{user_id}",
            "chatId": None,
            "reason": reason.value,
            "details": details,
            "content": {"text": text, "fileName": None, "sentAt": reviews[0]["createdAt"]},
            "status": ReportStatus.OPEN.value,
            "createdAt": datetime.now(timezone.utc).isoformat(),
        })
        try:
            dao.add_report(report)
        except DuplicateKeyError:
            # Its last alert is still open on an active ticket, which already shows this.
            ticket = dao.get_active_ticket(ReportSource.REVIEW.value, report.targetId)
            return jsonify({"ticketId": ticket.id if ticket else None, "alreadyOpen": True}), 200
        return jsonify({"id": report.id, "ticketId": add_report_to_ticket(dao, report)}), 201

    def _admin_scope():
        """Return the college an admin may see reports for, or None for every college."""
        return admin_college(auth.authenticate(
            request.cookies.get("tutor_session"), request.headers.get("User-Agent", "")))

    @app.route('/reports', methods=['GET'])
    def list_reports():
        """Reports the signed-in admin may see, newest first, without the message copy."""
        scope = _admin_scope()
        status = request.args.get("status")
        if status is not None and status not in {s.value for s in ReportStatus}:
            return jsonify({"error": f"status must be one of: {', '.join(s.value for s in ReportStatus)}"}), 400
        college_id = request.args.get("collegeId")
        if scope is not None:
            if college_id not in (None, scope):
                return jsonify({"error": "College administrators can only see their own college"}), 403
            college_id = scope
        reports = dao.list_reports(college_id=college_id, status=status)
        return jsonify({"reports": [
            {key: value for key, value in report.to_dict().items() if key != "content"} for report in reports
        ]}), 200

    @app.route('/reports/<report_id>', methods=['GET'])
    def get_report(report_id):
        """One report with the decrypted message copy. Reports outside the admin's college are hidden."""
        scope = _admin_scope()
        report = dao.get_report(report_id)
        if report is None or (scope is not None and report.collegeId != scope):
            return jsonify({"error": "Report not found"}), 404
        return jsonify(report.to_dict()), 200

    reviews = reviews_client or ReviewsClient(app.config["REVIEWS_API_URL"], app.config["MODERATION_SHARED_SECRET"])
    register_ticket_routes(app, dao, auth, sessions, reviews)
    payments = payments_client or PaymentsClient(app.config["PAYMENTS_API_URL"], app.config["MODERATION_SHARED_SECRET"])
    accounts = accounts_client or AccountsClient(app.config["USERS_INTERNAL_URL"], app.config["COLLEGE_SYNC_TOKEN"])
    register_help_ticket_routes(app, dao, auth, payments, sessions, accounts)
    register_sanction_routes(app, dao, auth, sessions)

    @app.errorhandler(AuthenticationError)
    def authentication_error(error):
        return jsonify({"error": str(error)}), error.status

    return app
