import base64
import hashlib
import hmac
import json
import os

import mongomock
import pytest

from moderation_svc.app import create_app
from moderation_svc.encryption import ContentCipher
from moderation_svc.models.Report import Report
from moderation_svc.moderation_dao.MongoModerationDAO import MongoModerationDAO

SECRET = "moderation-secret"
KEY = base64.b64encode(os.urandom(32)).decode()

MESSAGE_REPORT = {
    "source": "message",
    "reporterId": "student-1",
    "reportedUserId": "tutor-1",
    "collegeId": "college-1",
    "targetId": "message-1",
    "chatId": "chat-1",
    "reason": "harassment",
    "details": "Sent rude messages after the session.",
    "content": {"text": "you are useless", "fileName": None, "sentAt": "2026-11-29T09:00:00+00:00"},
}


@pytest.fixture
def dao(monkeypatch):
    monkeypatch.setattr(
        "moderation_svc.moderation_dao.MongoModerationDAO.MongoClient", mongomock.MongoClient,
    )
    return MongoModerationDAO(uri="mongodb://localhost", key=KEY)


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
    assert MongoModerationDAO(uri="mongodb://localhost", key=KEY).db.name == "other_db"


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
    assert "content" not in report
    expected = {key: value for key, value in MESSAGE_REPORT.items() if key != "content"}
    assert {key: report[key] for key in expected} == expected
    assert dao.get_report(report["id"]).to_dict() == {**report, "content": MESSAGE_REPORT["content"]}


def test_review_report_does_not_need_a_chat(client):
    payload = {**MESSAGE_REPORT, "source": "review", "targetId": "review-1"}
    del payload["chatId"]
    del payload["content"]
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
    ({"content": None}, "content is required"),
    ({"content": "you are useless"}, "content must be an object"),
    ({"content": {"text": "hi"}}, "content needs text and sentAt"),
    ({"content": {"text": "", "sentAt": "now"}}, "text or a fileName"),
    ({"content": {"text": "x" * 5001, "sentAt": "now"}}, "content is too long"),
    ({"content": {"text": "", "fileName": 3, "sentAt": "now"}}, "fileName must be a string"),
])
def test_invalid_reports_are_rejected(client, dao, change, error):
    response = file_report(client, {**MESSAGE_REPORT, **change})
    assert response.status_code == 400
    assert error in response.json["error"]
    assert dao.reports.count_documents({}) == 0


def test_body_must_be_a_json_object(client):
    assert file_report(client, ["not", "an", "object"]).status_code == 400


# Encrypted message copy (YGPT-101)

def test_message_copy_is_encrypted_in_the_database(client, dao):
    report_id = file_report(client, MESSAGE_REPORT).json["id"]

    stored = dao.reports.find_one({"id": report_id})
    assert isinstance(stored["content"], str)
    assert "useless" not in stored["content"]
    assert dao.get_report(report_id).content == MESSAGE_REPORT["content"]


def test_file_message_copy_keeps_the_file_name(client, dao):
    content = {"text": "", "fileName": "notes.pdf", "sentAt": "2026-11-29T09:00:00+00:00"}
    report_id = file_report(client, {**MESSAGE_REPORT, "content": content}).json["id"]
    assert dao.get_report(report_id).content == content


def test_copy_cannot_be_read_with_another_key(client, dao, monkeypatch):
    report_id = file_report(client, MESSAGE_REPORT).json["id"]
    monkeypatch.setattr("moderation_svc.moderation_dao.MongoModerationDAO.MongoClient", lambda *a, **k: dao.client)
    other = MongoModerationDAO(uri="mongodb://localhost", key=base64.b64encode(os.urandom(32)).decode())
    assert other.get_report(report_id).content is None


@pytest.mark.parametrize("key", [None, "", "not base64!", base64.b64encode(b"short").decode()])
def test_dao_needs_a_valid_key(monkeypatch, key):
    monkeypatch.setattr(
        "moderation_svc.moderation_dao.MongoModerationDAO.MongoClient", mongomock.MongoClient,
    )
    monkeypatch.delenv("MODERATION_KEY", raising=False)
    with pytest.raises(RuntimeError, match="MODERATION_KEY"):
        MongoModerationDAO(uri="mongodb://localhost", key=key)


def test_cipher_uses_a_new_nonce_each_time():
    cipher = ContentCipher(KEY)
    content = MESSAGE_REPORT["content"]
    assert cipher.encrypt(content) != cipher.encrypt(content)
    assert cipher.decrypt(cipher.encrypt(content)) == content
