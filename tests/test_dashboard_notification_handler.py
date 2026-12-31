import hashlib
import hmac
import json
from types import SimpleNamespace

import pytest
from flask import Flask

from dashboard_svc.notification_handler import (
    send_create_request_notification,
    send_new_message_notification,
)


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
    assert url == "http://notifications.test/send_notification/message_new"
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


def test_create_request_notification_is_sent_to_module_tutors_as_batch(app, monkeypatch):
    calls = []

    def post(url, **kwargs):
        calls.append((url, json.loads(kwargs["data"])))
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {})

    monkeypatch.setattr("dashboard_svc.notification_handler.requests.post", post)
    monkeypatch.setattr("dashboard_svc.routes.sessions.module_tutor_ids", lambda module_id: ["tutor-1", "student-1"])
    monkeypatch.setattr("dashboard_svc.routes.sessions._student_modules", lambda: {"module-1": "Databases"})

    with app.app_context():
        send_create_request_notification("request-1", "module-1", "student-1", "sam")

    url, body = calls[0]
    assert url == "http://notifications.test/send_notification_batch/tutor_request_created"
    assert body["recipient_ids"] == ["tutor-1"]
    assert body["payload"]["module_name"] == "Databases"


def test_new_message_notification_rejects_missing_recipient_details(app):
    with app.app_context(), pytest.raises(ValueError, match="details are required"):
        send_new_message_notification(
            recipient_id="",
            recipient_role="student",
            actor_id="sender-1",
            actor_name="Sender Name",
        )
