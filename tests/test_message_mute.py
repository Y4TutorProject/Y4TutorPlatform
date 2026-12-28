"""Muted and suspended people cannot send messages or files (YGPT-113)."""
import hashlib
import hmac
import io
import json

import pytest

import moderation_client
from moderation_client import ModerationUnavailable
from test_message_send import _socket, _text_payload

UNTIL = "2026-12-14T10:00:00+00:00"


@pytest.fixture
def blocks(monkeypatch, messaging_app_module):
    asked = []

    def set_reply(reply):
        def fake(config, user_id):
            asked.append(user_id)
            if isinstance(reply, Exception):
                raise reply
            return {"mutedUntil": None, "suspendedAt": None, **reply}
        monkeypatch.setattr(messaging_app_module, "get_send_blocks", fake)
        return asked
    return set_reply


def upload(client):
    return client.post("/mychats/chat/c1/files", data={"file": (io.BytesIO(b"a,b"), "a.csv", "text/csv")})


def test_muted_person_cannot_send(app, client, login, chat, dao, emitted, blocks):
    asked = blocks({"mutedUntil": UNTIL})
    login("1")
    reply = _socket(app, client, "1").emit("message", _text_payload(), callback=True)
    assert reply["ok"] is False and reply["mutedUntil"] == UNTIL
    response = upload(client)
    assert response.status_code == 403 and response.json["mutedUntil"] == UNTIL
    assert dao.get_messages("c1") == [] and dao.files == {} and emitted == []
    assert asked == ["1", "1"]
    assert client.get("/mychats/chat/c1").status_code == 200


@pytest.mark.parametrize("reply", [{}, ModerationUnavailable("down")])
def test_others_can_send_even_if_moderation_is_down(app, client, login, chat, dao, emitted, blocks, reply):
    blocks(reply)
    login("1")
    assert _socket(app, client, "1").emit("message", _text_payload(), callback=True)["ok"] is True
    assert upload(client).status_code == 201
    assert len(dao.get_messages("c1")) == 2


@pytest.mark.parametrize("started, allowed", [
    (None, False), ("2026-12-07T09:00:00+00:00", False), ("2026-12-07T11:00:00+00:00", True),
])
def test_suspension_stops_chats_that_were_already_open(app, client, login, chat, dao, emitted, blocks, started, allowed):
    blocks({"suspendedAt": "2026-12-07T10:00:00+00:00"})
    login("1")
    if started:
        with client.session_transaction() as session:
            session["startedAt"] = started
    reply = _socket(app, client, "1").emit("message", _text_payload(), callback=True)
    assert reply["ok"] is allowed
    assert allowed or "suspended" in reply["error"]
    assert upload(client).status_code == (201 if allowed else 403)
    assert len(dao.get_messages("c1")) == (2 if allowed else 0)


def test_opening_messages_records_when(app, client, dao):
    app.config["DASHBOARD_SHARED_SECRET"] = "secret"
    body = json.dumps({"user": {"id": "1", "username": "alice", "status": "active"}}).encode()
    signature = hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    response = client.post("/mychats/me", data=body, content_type="application/json",
                           headers={"X-Dashboard-Signature": signature})
    assert response.status_code == 200
    with client.session_transaction() as session:
        assert session["startedAt"]


def test_client_asks_moderation(monkeypatch):
    config = {"MODERATION_API_URL": "http://moderation.test", "MODERATION_SHARED_SECRET": "secret"}

    def reply(request, timeout):
        assert request.full_url == "http://moderation.test/internal/can-send"
        assert json.loads(request.data) == {"userId": "1"}
        assert request.get_header("X-moderation-signature")
        response = io.BytesIO(json.dumps({"mutedUntil": UNTIL}).encode())
        response.status = 200
        return response

    monkeypatch.setattr(moderation_client, "urlopen", reply)
    assert moderation_client.get_send_blocks(config, "1") == {"mutedUntil": UNTIL}
    monkeypatch.setattr(moderation_client, "_post", lambda *args, **kwargs: (401, {}))
    with pytest.raises(ModerationUnavailable):
        moderation_client.get_send_blocks(config, "1")
