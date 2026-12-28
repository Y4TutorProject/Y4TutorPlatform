import hashlib
import hmac
import io
import json
from urllib.error import HTTPError, URLError

import pytest

import moderation_client
from messaging_svc.models.Message import Message


@pytest.fixture
def message(dao, chat):
    """A message from bob (user 2) in chat c1."""
    sent = Message({
        "id": "7",
        "chatId": "c1",
        "senderId": "2",
        "message": "something rude",
        "timestamp": "2026-01-01T00:00:00+00:00",
    })
    dao.add_message(sent)
    return sent


@pytest.fixture
def filed(monkeypatch, messaging_app_module):
    """Records reports sent to moderation and answers with `reply`."""
    class Recorder(list):
        reply = (201, {"id": "report-1", "status": "open"})

    recorder = Recorder()

    def fake_file_report(config, report):
        recorder.append(report)
        if isinstance(recorder.reply, Exception):
            raise recorder.reply
        return recorder.reply

    monkeypatch.setattr(messaging_app_module, "file_report", fake_file_report)
    return recorder


def report(client, chat_id="c1", message_id="7", body=None):
    return client.post(f"/mychats/chat/{chat_id}/messages/{message_id}/report",
                       json={"reason": "harassment", "details": "Rude after the session"} if body is None else body)


def test_member_can_report_the_other_members_message(client, login, message, filed):
    login("1")
    with client.session_transaction() as session:
        session["college"] = "college-1"

    response = report(client)

    assert response.status_code == 201
    assert response.json == {"reportId": "report-1", "status": "open"}
    assert filed == [{
        "source": "message",
        "reporterId": "1",
        "reportedUserId": "2",
        "reporterUsername": "alice",
        "reportedUsername": "bob",
        "collegeId": "college-1",
        "targetId": "7",
        "chatId": "c1",
        "reason": "harassment",
        "details": "Rude after the session",
        "content": {"text": "something rude", "fileName": None, "sentAt": "2026-01-01T00:00:00+00:00"},
    }]


def test_file_message_copy_includes_the_file_name(client, login, dao, chat, filed):
    dao.add_message(Message({
        "id": "9", "chatId": "c1", "senderId": "2", "message": "", "messageType": "file",
        "timestamp": "2026-01-01T00:00:00+00:00", "file_id": "f1", "file_name": "notes.pdf",
        "mime_type": "application/pdf", "file_size": 3,
    }))
    login("1")
    assert report(client, message_id="9").status_code == 201
    assert filed[0]["content"] == {"text": "", "fileName": "notes.pdf", "sentAt": "2026-01-01T00:00:00+00:00"}


def test_cannot_report_own_message(client, login, message, filed):
    login("2")
    response = report(client)
    assert response.status_code == 400
    assert filed == []


@pytest.mark.parametrize("user_id", [None, "3"])
def test_non_members_cannot_report(client, login, message, filed, user_id):
    if user_id:
        login(user_id)
    assert report(client).status_code == 404
    assert filed == []


def test_message_must_belong_to_the_chat(client, login, dao, chat, filed):
    dao.add_message(Message({"id": "8", "chatId": "other-chat", "senderId": "2",
                             "message": "hi", "timestamp": "2026-01-01T00:00:00+00:00"}))
    login("1")
    assert report(client, message_id="8").status_code == 404
    assert report(client, message_id="missing").status_code == 404
    assert filed == []


def test_body_must_be_json_object(client, login, message, filed):
    login("1")
    assert report(client, body=["harassment"]).status_code == 400
    assert filed == []


@pytest.mark.parametrize("status, error", [
    (400, "reason must be one of: harassment, spam"),
    (409, "You have already reported this"),
    (429, "You have sent too many reports. Try again later."),
])
def test_moderation_errors_for_the_user_are_passed_on(client, login, message, filed, status, error):
    filed.reply = (status, {"error": error})
    login("1")
    response = report(client)
    assert response.status_code == status
    assert response.json["error"] == error


@pytest.mark.parametrize("reply", [moderation_client.ModerationUnavailable("down"), (401, {}), (500, {})])
def test_moderation_failures_return_503(client, login, message, filed, reply):
    filed.reply = reply
    login("1")
    response = report(client)
    assert response.status_code == 503
    assert "unavailable" in response.json["error"]


def test_chat_list_request_saves_the_users_college(app, client):
    app.config["DASHBOARD_SHARED_SECRET"] = "dashboard-secret"
    body = json.dumps({"user": {"id": "1", "username": "alice", "status": "active",
                                "college_id": "college-1"}}).encode()
    signature = hmac.new(b"dashboard-secret", body, hashlib.sha256).hexdigest()

    response = client.post("/mychats/me", data=body, content_type="application/json",
                           headers={"X-Dashboard-Signature": signature})

    assert response.status_code == 200
    with client.session_transaction() as session:
        assert session["college"] == "college-1"


# moderation_client

CONFIG = {"MODERATION_API_URL": "http://moderation.test/", "MODERATION_SHARED_SECRET": "secret"}


def test_client_signs_the_report_body(monkeypatch):
    sent = {}

    class Response(io.BytesIO):
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout):
        sent["url"] = request.full_url
        sent["body"] = request.data
        sent["signature"] = request.get_header("X-moderation-signature")
        return Response(b'{"id": "r1"}')

    monkeypatch.setattr(moderation_client, "urlopen", fake_urlopen)
    status, body = moderation_client.file_report(CONFIG, {"reason": "spam"})

    assert (status, body) == (201, {"id": "r1"})
    assert sent["url"] == "http://moderation.test/internal/reports"
    assert sent["signature"] == hmac.new(b"secret", sent["body"], hashlib.sha256).hexdigest()


def test_client_returns_error_status_and_body(monkeypatch):
    def refuse(request, timeout):
        raise HTTPError(request.full_url, 400, "bad", {}, io.BytesIO(b'{"error": "bad reason"}'))

    monkeypatch.setattr(moderation_client, "urlopen", refuse)
    assert moderation_client.file_report(CONFIG, {}) == (400, {"error": "bad reason"})


@pytest.mark.parametrize("config", [{}, {"MODERATION_API_URL": "http://moderation.test"},
                                    {"MODERATION_SHARED_SECRET": "secret"}])
def test_client_needs_url_and_secret(config):
    with pytest.raises(moderation_client.ModerationUnavailable):
        moderation_client.file_report(config, {})


def test_client_reports_unreachable_service(monkeypatch):
    def down(request, timeout):
        raise URLError("connection refused")

    monkeypatch.setattr(moderation_client, "urlopen", down)
    with pytest.raises(moderation_client.ModerationUnavailable):
        moderation_client.file_report(CONFIG, {})
