import hashlib
import hmac
import json
from types import SimpleNamespace

import pytest
from flask import Flask

from dashboard_svc.notification_handler import send_new_message_notification


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["NOTIFICATIONS_API_URL"] = "http://notifications.test/"
    app.config["DASHBOARD_SHARED_SECRET"] = "dashboard-secret"
    return app


def test_new_message_notification_posts_actor_and_conversation_context(app, monkeypatch):
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"id": "notification-1"},
        )

    monkeypatch.setattr("dashboard_svc.notification_handler.requests.post", post)

    with app.app_context():
        result = send_new_message_notification(
            recipient_id="recipient-1",
            recipient_role="student",
            actor_id="sender-1",
            actor_name="Sender Name",
        )

    assert result == {"id": "notification-1"}
    url, kwargs = calls[0]
    assert url == "http://notifications.test/send_notification/message.new"
    assert kwargs["timeout"] == 5
    expected_payload = {
        "recipient_id": "recipient-1",
        "recipient_role": "student",
        "actor_id": "sender-1",
        "payload": {
            "actor_name": "Sender Name",
            "link": "/getmessages?user_id=sender-1&username=Sender+Name",
        },
    }
    expected_body = json.dumps(expected_payload, separators=(",", ":")).encode()
    assert kwargs["data"] == expected_body
    assert kwargs["headers"]["Content-Type"] == "application/json"
    assert kwargs["headers"]["X-Dashboard-Signature"] == hmac.new(
        b"dashboard-secret", expected_body, hashlib.sha256
    ).hexdigest()


def test_new_message_notification_rejects_missing_recipient_details(app):
    with app.app_context(), pytest.raises(ValueError, match="details are required"):
        send_new_message_notification(
            recipient_id="",
            recipient_role="student",
            actor_id="sender-1",
            actor_name="Sender Name",
        )
