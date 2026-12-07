"""Muted people cannot send messages or files, but can still read (YGPT-113)."""
import io
import json

import pytest

import moderation_client
from moderation_client import ModerationUnavailable
from test_message_send import _socket, _text_payload

UNTIL = "2026-12-14T10:00:00+00:00"


@pytest.fixture
def mute(monkeypatch):
    asked = []

    def set_reply(reply):
        def fake(config, user_id):
            asked.append(user_id)
            if isinstance(reply, Exception):
                raise reply
            return reply
        monkeypatch.setattr("app.get_muted_until", fake)
        return asked
    return set_reply


def upload(client):
    return client.post("/mychats/chat/c1/files", data={"file": (io.BytesIO(b"a,b"), "a.csv", "text/csv")})


def test_muted_person_cannot_send(app, client, login, chat, dao, emitted, mute):
    asked = mute(UNTIL)
    login("1")
    reply = _socket(app, client, "1").emit("message", _text_payload(), callback=True)
    assert reply["ok"] is False and reply["mutedUntil"] == UNTIL
    response = upload(client)
    assert response.status_code == 403 and response.json["mutedUntil"] == UNTIL
    assert dao.get_messages("c1") == [] and dao.files == {} and emitted == []
    assert asked == ["1", "1"]
    assert client.get("/mychats/chat/c1").status_code == 200


@pytest.mark.parametrize("reply", [None, ModerationUnavailable("down")])
def test_others_can_send_even_if_moderation_is_down(app, client, login, chat, dao, emitted, mute, reply):
    mute(reply)
    login("1")
    assert _socket(app, client, "1").emit("message", _text_payload(), callback=True)["ok"] is True
    assert upload(client).status_code == 201
    assert len(dao.get_messages("c1")) == 2


def test_client_asks_moderation(monkeypatch):
    config = {"MODERATION_API_URL": "http://moderation.test", "MODERATION_SHARED_SECRET": "secret"}

    def reply(request, timeout):
        assert request.full_url == "http://moderation.test/internal/mutes"
        assert json.loads(request.data) == {"userId": "1"}
        assert request.get_header("X-moderation-signature")
        response = io.BytesIO(json.dumps({"mutedUntil": UNTIL}).encode())
        response.status = 200
        return response

    monkeypatch.setattr(moderation_client, "urlopen", reply)
    assert moderation_client.get_muted_until(config, "1") == UNTIL
    monkeypatch.setattr(moderation_client, "_post", lambda *args, **kwargs: (401, {}))
    with pytest.raises(ModerationUnavailable):
        moderation_client.get_muted_until(config, "1")
