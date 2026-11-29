import hashlib
import hmac
import os
import uuid
from datetime import datetime, timezone

from flask import Flask, jsonify, request

from moderation_svc.models.Report import Report
from moderation_svc.objects.ReportReason import ReportReason
from moderation_svc.objects.ReportSource import ReportSource
from moderation_svc.objects.ReportStatus import ReportStatus

REQUIRED_FIELDS = ["source", "reporterId", "reportedUserId", "targetId", "reason"]
MAX_DETAILS_LENGTH = 1000


def create_app(config=None, dao=None):
    """Create the moderation API. Tickets are added in YGPT-78."""
    app = Flask(__name__)
    app.config.from_mapping(
        MODERATION_SHARED_SECRET=os.environ.get("MODERATION_SHARED_SECRET"),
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
            return None, f"reason must be one of: {', '.join(r.value for r in ReportReason)}"
        if data["reporterId"] == data["reportedUserId"]:
            return None, "reporterId and reportedUserId must be different"
        if source == ReportSource.MESSAGE and not isinstance(data.get("chatId"), str):
            return None, "chatId is required for message reports"
        for field in ("collegeId", "chatId", "details"):
            if data.get(field) is not None and not isinstance(data[field], str):
                return None, f"{field} must be a string"
        details = (data.get("details") or "").strip()
        if len(details) > MAX_DETAILS_LENGTH:
            return None, f"details must be {MAX_DETAILS_LENGTH} characters or fewer"

        return Report({
            "id": str(uuid.uuid4()),
            "source": source.value,
            "reporterId": data["reporterId"],
            "reportedUserId": data["reportedUserId"],
            "collegeId": data.get("collegeId") or None,
            "targetId": data["targetId"],
            "chatId": data.get("chatId") if source == ReportSource.MESSAGE else None,
            "reason": reason.value,
            "details": details,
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
        dao.add_report(report)
        return jsonify(report.to_dict()), 201

    return app
