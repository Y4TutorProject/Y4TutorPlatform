import json
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard_svc"))

from dashboard_svc.app import create_app


@pytest.fixture
def dashboard(monkeypatch):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "dashboard-test-secret",
            "WTF_CSRF_ENABLED": False,
            "USERS_API_URL": "http://users.test",
            "DASHBOARD_SHARED_SECRET": "dashboard-secret",
            "NOTIFICATIONS_API_URL": "http://notifications.test",
        }
    )
    client = app.test_client()
    client.set_cookie("tutor_session", "signed-session")

    def user_lookup(upstream, timeout):
        if upstream.full_url.endswith("/users/me"):
            return BytesIO(json.dumps({"user": {
                "id": "sender-1",
                "username": "Sender",
                "email_verified": True,
                "roles": ["student"],
                "status": "active",
            }}).encode())
        if upstream.full_url.endswith("/users/recipient-1"):
            return BytesIO(json.dumps({"user": {
                "id": "recipient-1",
                "username": "Recipient",
                "roles": ["tutor"],
            }}).encode())
        pytest.fail(f"Unexpected users service request: {upstream.full_url}")

    monkeypatch.setattr(app.extensions["users_opener"], "open", user_lookup)
    return app, client


def test_dashboard_notifies_other_chat_member_after_callback(dashboard, monkeypatch):
    app, client = dashboard
    messaging_calls = []
    notification_calls = []

    def messaging_post(session, path, payload):
        messaging_calls.append((path, payload))
        return SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {
                "chats": [
                    {"chatId": "chat-1", "otherUserId": "recipient-1"},
                ],
            },
        )

    def send_notification(**kwargs):
        notification_calls.append(kwargs)

    monkeypatch.setattr("dashboard_svc.routes.messaging.messaging_post", messaging_post)
    monkeypatch.setattr(
        "dashboard_svc.routes.messaging.send_new_message_notification",
        send_notification,
    )

    response = client.post(
        "/notifications/new-message",
        json={"chatId": "chat-1"},
    )

    assert response.status_code == 202
    assert response.json == {"sent": True}
    assert messaging_calls[0][0] == "/mychats/me"
    assert messaging_calls[0][1]["user"]["id"] == "sender-1"
    assert notification_calls == [{
        "recipient_id": "recipient-1",
        "recipient_role": "tutor",
        "actor_id": "sender-1",
        "actor_name": "Sender",
    }]


def test_dashboard_does_not_notify_for_a_chat_the_user_does_not_have(
    dashboard,
    monkeypatch,
):
    app, client = dashboard
    notifications = []

    monkeypatch.setattr(
        "dashboard_svc.routes.messaging.messaging_post",
        lambda *args: SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {"chats": []},
        ),
    )
    monkeypatch.setattr(
        "dashboard_svc.routes.messaging.send_new_message_notification",
        lambda **kwargs: notifications.append(kwargs),
    )

    response = client.post(
        "/notifications/new-message",
        json={"chatId": "not-the-users-chat"},
    )

    assert response.status_code == 404
    assert notifications == []
