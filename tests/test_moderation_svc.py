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
    data = {**MESSAGE_REPORT, "id": "r1", "status": "open", "createdAt": "2026-11-29T10:00:00+00:00",
            "reporterUsername": "student", "reportedUsername": "tutor"}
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
    assert report["ticketId"]
    stored = {key: value for key, value in report.items() if key != "ticketId"}
    assert dao.get_report(report["id"]).to_dict() == {**stored, "content": MESSAGE_REPORT["content"]}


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


# Admin report endpoints (YGPT-102)

from io import BytesIO  # noqa: E402
from urllib.error import HTTPError, URLError  # noqa: E402

from moderation_svc.users_auth import AuthenticationError, UsersAuthClient  # noqa: E402

PLATFORM_ADMIN = {"id": "p1", "roles": ["platform_admin"], "email_verified": True}
COLLEGE_ADMIN = {"id": "a1", "roles": ["college_admin"], "college_id": "college-1", "email_verified": True}
OTHER_COLLEGE_ADMIN = {"id": "a2", "roles": ["college_admin"], "college_id": "college-2", "email_verified": True}
STUDENT = {"id": "s1", "roles": ["student"], "college_id": "college-1", "email_verified": True}


class FakeAuth:
    """Stands in for the users API: answers with `user`, or raises `error`."""

    def __init__(self):
        self.user = PLATFORM_ADMIN
        self.error = None

    def authenticate(self, session_cookie, user_agent):
        if self.error:
            raise self.error
        if not session_cookie:
            raise AuthenticationError("Authentication required.", 401)
        return self.user


@pytest.fixture
def auth():
    return FakeAuth()


@pytest.fixture
def admin_client(dao, auth):
    app = create_app({"TESTING": True, "MODERATION_SHARED_SECRET": SECRET}, dao=dao, auth_client=auth)
    client = app.test_client()
    client.set_cookie("tutor_session", "signed-session")
    return client


@pytest.fixture
def reports(admin_client):
    """Three filed reports: two for college-1 (one newer), one with no college."""
    ids = {}
    for name, college in [("older", "college-1"), ("newer", "college-1"), ("no_college", None)]:
        ids[name] = file_report(admin_client, {**MESSAGE_REPORT, "collegeId": college, "targetId": name}).json["id"]
    return ids


def listed(client, query=""):
    response = client.get("/reports" + query)
    assert response.status_code == 200, response.json
    return [report["targetId"] for report in response.json["reports"]]


def test_platform_admin_sees_every_report_newest_first(admin_client, reports):
    assert listed(admin_client) == ["no_college", "newer", "older"]


def test_platform_admin_can_filter_by_college_and_status(admin_client, dao, reports):
    assert listed(admin_client, "?collegeId=college-1") == ["newer", "older"]
    dao.reports.update_one({"id": reports["older"]}, {"$set": {"status": "closed"}})
    assert listed(admin_client, "?status=open") == ["no_college", "newer"]
    assert listed(admin_client, "?status=closed") == ["older"]


def test_college_admin_only_sees_their_college(admin_client, auth, reports):
    auth.user = COLLEGE_ADMIN
    assert listed(admin_client) == ["newer", "older"]
    assert listed(admin_client, "?collegeId=college-1") == ["newer", "older"]
    assert admin_client.get("/reports?collegeId=college-2").status_code == 403

    auth.user = OTHER_COLLEGE_ADMIN
    assert listed(admin_client) == []


def test_list_leaves_out_the_message_copy(admin_client, reports):
    for report in admin_client.get("/reports").json["reports"]:
        assert "content" not in report


def test_report_detail_includes_the_decrypted_copy(admin_client, auth, reports):
    auth.user = COLLEGE_ADMIN
    response = admin_client.get(f"/reports/{reports['older']}")
    assert response.status_code == 200
    assert response.json["content"] == MESSAGE_REPORT["content"]
    assert response.json["collegeId"] == "college-1"


def test_reports_outside_a_college_admins_college_are_hidden(admin_client, auth, reports):
    auth.user = OTHER_COLLEGE_ADMIN
    assert admin_client.get(f"/reports/{reports['older']}").status_code == 404
    auth.user = COLLEGE_ADMIN
    assert admin_client.get(f"/reports/{reports['no_college']}").status_code == 404
    assert admin_client.get("/reports/missing").status_code == 404


def test_platform_admin_sees_reports_with_no_college(admin_client, reports):
    assert admin_client.get(f"/reports/{reports['no_college']}").status_code == 200


@pytest.mark.parametrize("user", [STUDENT, {**COLLEGE_ADMIN, "college_id": None},
                                  {"id": "t1", "roles": ["tutor", "student"], "email_verified": True}])
def test_other_accounts_are_refused(admin_client, auth, reports, user):
    auth.user = user
    assert admin_client.get("/reports").status_code == 403
    assert admin_client.get(f"/reports/{reports['older']}").status_code == 403


def test_signed_out_requests_get_401(admin_client, reports):
    admin_client.delete_cookie("tutor_session")
    assert admin_client.get("/reports").status_code == 401
    assert admin_client.get(f"/reports/{reports['older']}").status_code == 401


def test_users_service_outage_returns_503(admin_client, auth):
    auth.error = AuthenticationError("Authentication service temporarily unavailable.", 503)
    assert admin_client.get("/reports").status_code == 503


def test_invalid_status_filter_is_rejected(admin_client):
    assert admin_client.get("/reports?status=pending").status_code == 400


def test_admin_routes_do_not_need_the_internal_signature(admin_client):
    assert admin_client.get("/reports").status_code == 200


# UsersAuthClient

class Answer(BytesIO):
    status = 200


class Opener:
    def __init__(self, result):
        self.result = result
        self.request = None

    def open(self, request, timeout):
        self.request = request
        if isinstance(self.result, Exception):
            raise self.result
        return Answer(json.dumps({"user": self.result}).encode())


def test_auth_client_forwards_the_session_and_returns_the_user():
    client = UsersAuthClient("http://gateway/api/users/")
    client.opener = Opener(COLLEGE_ADMIN)
    assert client.authenticate("cookie-value", "Browser/1.0") == COLLEGE_ADMIN
    assert client.opener.request.full_url == "http://gateway/api/users/users/me"
    assert "tutor_session=cookie-value" in client.opener.request.get_header("Cookie")
    assert client.opener.request.get_header("User-agent") == "Browser/1.0"


@pytest.mark.parametrize("result, status", [
    (HTTPError("u", 401, "no", {}, BytesIO(b"{}")), 401),
    (HTTPError("u", 500, "err", {}, BytesIO(b"{}")), 503),
    (URLError("down"), 503),
    ({**COLLEGE_ADMIN, "email_verified": False}, 401),
])
def test_auth_client_errors(result, status):
    client = UsersAuthClient("http://gateway/api/users")
    client.opener = Opener(result)
    with pytest.raises(AuthenticationError) as error:
        client.authenticate("cookie-value", "Browser/1.0")
    assert error.value.status == status


def test_auth_client_needs_a_cookie():
    with pytest.raises(AuthenticationError) as error:
        UsersAuthClient("http://gateway/api/users").authenticate(None, "Browser/1.0")
    assert error.value.status == 401


# Duplicate and rate-limit checks (YGPT-103)

def test_same_person_cannot_report_the_same_message_twice(client, dao):
    assert file_report(client, MESSAGE_REPORT).status_code == 201
    response = file_report(client, MESSAGE_REPORT)
    assert response.status_code == 409
    assert "already reported" in response.json["error"]
    assert dao.reports.count_documents({}) == 1


def test_others_and_other_targets_can_still_be_reported(client, dao):
    assert file_report(client, MESSAGE_REPORT).status_code == 201
    assert file_report(client, {**MESSAGE_REPORT, "targetId": "message-2"}).status_code == 201
    assert file_report(client, {**MESSAGE_REPORT, "reporterId": "student-2"}).status_code == 201
    review = {**MESSAGE_REPORT, "source": "review", "chatId": None}
    assert file_report(client, review).status_code == 201
    assert dao.reports.count_documents({}) == 4


def test_can_report_again_once_the_earlier_report_is_closed(client, dao):
    report_id = file_report(client, MESSAGE_REPORT).json["id"]
    dao.reports.update_one({"id": report_id}, {"$set": {"status": "closed"}})
    assert file_report(client, MESSAGE_REPORT).status_code == 201


def test_database_index_stops_duplicates_that_arrive_together(client, dao, monkeypatch):
    # Both requests pass the app's check before either is saved; the index refuses the second.
    dao.setup_database()  # the service does this at startup; the test fixture skips it
    assert "one_open_report_per_target" in dao.reports.index_information()
    monkeypatch.setattr(dao, "has_open_report", lambda *args: False)
    assert file_report(client, MESSAGE_REPORT).status_code == 201
    assert file_report(client, MESSAGE_REPORT).status_code == 409
    assert dao.reports.count_documents({}) == 1


@pytest.fixture
def limited_client(dao):
    app = create_app({"TESTING": True, "MODERATION_SHARED_SECRET": SECRET, "MODERATION_REPORT_LIMIT": 3}, dao=dao)
    return app.test_client()


def test_reports_are_limited_per_person_per_hour(limited_client, dao):
    for number in range(3):
        assert file_report(limited_client, {**MESSAGE_REPORT, "targetId": f"m{number}"}).status_code == 201
    response = file_report(limited_client, {**MESSAGE_REPORT, "targetId": "m3"})
    assert response.status_code == 429
    assert "too many reports" in response.json["error"]
    assert dao.reports.count_documents({}) == 3

    # The limit is per person.
    assert file_report(limited_client, {**MESSAGE_REPORT, "reporterId": "student-2", "targetId": "m3"}).status_code == 201


def test_reports_older_than_an_hour_do_not_count(limited_client, dao):
    for number in range(3):
        file_report(limited_client, {**MESSAGE_REPORT, "targetId": f"m{number}"})
    dao.reports.update_many({}, {"$set": {"createdAt": "2020-01-01T00:00:00+00:00"}})
    assert file_report(limited_client, {**MESSAGE_REPORT, "targetId": "m3"}).status_code == 201


def test_repeat_report_says_already_reported_even_at_the_limit(limited_client):
    for number in range(3):
        file_report(limited_client, {**MESSAGE_REPORT, "targetId": f"m{number}"})
    assert file_report(limited_client, {**MESSAGE_REPORT, "targetId": "m0"}).status_code == 409


def test_limit_defaults_to_ten(dao, monkeypatch):
    monkeypatch.delenv("MODERATION_REPORT_LIMIT", raising=False)
    assert create_app({"TESTING": True}, dao=dao).config["MODERATION_REPORT_LIMIT"] == 10
