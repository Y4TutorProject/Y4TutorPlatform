import hashlib
import hmac
import json

import mongomock
import pytest

from moderation_svc.app import create_app
from moderation_svc.models.Report import Report
from moderation_svc.moderation_dao.MongoModerationDAO import MongoModerationDAO

SECRET = "moderation-secret"

MESSAGE_REPORT = {
    "source": "message",
    "reporterId": "student-1",
    "reportedUserId": "tutor-1",
    "collegeId": "college-1",
    "targetId": "message-1",
    "chatId": "chat-1",
    "reason": "harassment",
    "details": "Sent rude messages after the session.",
}


@pytest.fixture
def dao(monkeypatch):
    monkeypatch.setattr(
        "moderation_svc.moderation_dao.MongoModerationDAO.MongoClient", mongomock.MongoClient,
    )
    return MongoModerationDAO(uri="mongodb://localhost")


@pytest.fixture
def client(dao):
    return create_app({"TESTING": True, "MODERATION_SHARED_SECRET": SECRET}, dao=dao).test_client()


def file_report(client, payload, secret=SECRET):
    """POST a report signed the way messaging_svc will sign it."""
    body = json.dumps(payload).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/internal/reports", data=body, content_type="application/json",
                       headers={"X-Moderation-Signature": signature})


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json == {"status": "healthy"}


def test_setup_creates_unique_report_and_ticket_ids(dao):
    dao.setup_database()
    for collection in (dao.reports, dao.tickets):
        unique_id = [index for index in collection.index_information().values() if index["key"] == [("id", 1)]]
        assert unique_id and unique_id[0]["unique"] is True


def test_dao_uses_configured_database_name(monkeypatch):
    monkeypatch.setattr(
        "moderation_svc.moderation_dao.MongoModerationDAO.MongoClient", mongomock.MongoClient,
    )
    monkeypatch.setenv("MONGO_DB_NAME", "other_db")
    assert MongoModerationDAO(uri="mongodb://localhost").db.name == "other_db"


# Report model (YGPT-100)

def test_report_round_trips_through_dict():
    data = {**MESSAGE_REPORT, "id": "r1", "status": "open", "createdAt": "2026-11-29T10:00:00+00:00"}
    assert Report(data).to_dict() == data


def test_report_rejects_unknown_reason():
    with pytest.raises(ValueError):
        Report({**MESSAGE_REPORT, "id": "r1", "status": "open", "createdAt": "now", "reason": "rude"})


# Filing reports (YGPT-98)

def test_health_needs_no_signature(client):
    assert client.get("/health").status_code == 200


def test_filing_requires_a_valid_signature(client, dao):
    assert client.post("/internal/reports", json=MESSAGE_REPORT).status_code == 401
    assert file_report(client, MESSAGE_REPORT, secret="wrong").status_code == 401
    assert dao.reports.count_documents({}) == 0


def test_filing_is_refused_when_no_secret_is_configured(dao):
    client = create_app({"TESTING": True, "MODERATION_SHARED_SECRET": None}, dao=dao).test_client()
    assert file_report(client, MESSAGE_REPORT).status_code == 401


def test_message_report_is_stored_as_open(client, dao):
    response = file_report(client, MESSAGE_REPORT)

    assert response.status_code == 201
    report = response.json
    assert report["status"] == "open"
    assert report["createdAt"]
    assert {key: report[key] for key in MESSAGE_REPORT} == MESSAGE_REPORT
    assert dao.get_report(report["id"]).to_dict() == report


def test_review_report_does_not_need_a_chat(client):
    payload = {**MESSAGE_REPORT, "source": "review", "targetId": "review-1"}
    del payload["chatId"]
    response = file_report(client, payload)
    assert response.status_code == 201
    assert response.json["chatId"] is None


def test_optional_fields_default_to_empty(client):
    payload = {key: value for key, value in MESSAGE_REPORT.items() if key not in ("collegeId", "details")}
    response = file_report(client, payload)
    assert response.status_code == 201
    assert response.json["collegeId"] is None
    assert response.json["details"] == ""


@pytest.mark.parametrize("change, error", [
    ({"reporterId": ""}, "Missing fields: reporterId"),
    ({"reason": None}, "Missing fields: reason"),
    ({"source": "email"}, "source must be one of"),
    ({"reason": "rude"}, "reason must be one of"),
    ({"reportedUserId": "student-1"}, "must be different"),
    ({"chatId": None}, "chatId is required"),
    ({"collegeId": 5}, "collegeId must be a string"),
    ({"details": "x" * 1001}, "1000 characters or fewer"),
])
def test_invalid_reports_are_rejected(client, dao, change, error):
    response = file_report(client, {**MESSAGE_REPORT, **change})
    assert response.status_code == 400
    assert error in response.json["error"]
    assert dao.reports.count_documents({}) == 0


def test_body_must_be_a_json_object(client):
    assert file_report(client, ["not", "an", "object"]).status_code == 400
