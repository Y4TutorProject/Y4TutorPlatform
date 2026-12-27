import hashlib
import hmac
import json

import pytest

from notification_svc import create_app
from notification_svc.notification_service import NotificationService


class StubStore:
    def __init__(self):
        self.connected = False
        self.indexes_ready = False

    def connect_to_database(self):
        self.connected = True

    def ensure_indexes(self):
        self.indexes_ready = True


def signed_headers(body):
    signature = hmac.new(
        b"dashboard-secret",
        body,
        hashlib.sha256,
    ).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Dashboard-Signature": signature,
    }


def test_create_app_initializes_store_and_notification_service():
    store = StubStore()

    app = create_app(config={"SECRET_KEY": "s" * 32}, dao=store)

    assert store.connected
    assert store.indexes_ready
    assert app.extensions["notification_dao"] is store
    assert isinstance(app.extensions["notification_service"], NotificationService)
    response = app.test_client().get("/not-configured-yet")
    assert response.status_code == 404
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_create_app_requires_a_secret():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(config={}, dao=StubStore())


def test_send_notification_route_passes_service_arguments_by_name():
    app = create_app(
        config={
            "SECRET_KEY": "s" * 32,
            "DASHBOARD_SHARED_SECRET": "dashboard-secret",
            "WTF_CSRF_ENABLED": False,
        },
        dao=StubStore(),
    )

    class ServiceStub:
        def send_notification(self, **kwargs):
            self.kwargs = kwargs
            return {"id": "notification-1"}

    service = ServiceStub()
    app.extensions["notification_service"] = service
    body = json.dumps({
            "recipient_id": "student-42",
            "recipient_role": "student",
            "payload": {"student_name": "Aisling"},
            "recipient_email": "student@example.test",
            "actor_id": "tutor-7",
        }, separators=(",", ":")).encode()
    response = app.test_client().post(
        "/send_notification/session_updated",
        data=body,
        headers=signed_headers(body),
    )

    assert response.status_code == 201
    assert response.json == {"id": "notification-1"}
    assert service.kwargs == {
        "notification_type": "session_updated",
        "recipient_id": "student-42",
        "recipient_role": "student",
        "payload": {"student_name": "Aisling"},
        "recipient_email": "student@example.test",
        "actor_id": "tutor-7",
    }


def test_send_notification_route_rejects_missing_recipient_id():
    app = create_app(
        config={
            "SECRET_KEY": "s" * 32,
            "DASHBOARD_SHARED_SECRET": "dashboard-secret",
            "WTF_CSRF_ENABLED": False,
        },
        dao=StubStore(),
    )
    body = json.dumps({"recipient_role": "student"}, separators=(",", ":")).encode()
    response = app.test_client().post(
        "/send_notification/session_updated",
        data=body,
        headers=signed_headers(body),
    )

    assert response.status_code == 400
    assert response.json == {"error": "recipient_id is required."}


def test_send_notification_route_requires_trusted_dashboard_signature():
    app = create_app(
        config={
            "SECRET_KEY": "s" * 32,
            "DASHBOARD_SHARED_SECRET": "dashboard-secret",
        },
        dao=StubStore(),
    )

    response = app.test_client().post(
        "/send_notification/message.new",
        json={"recipient_id": "student-42", "recipient_role": "student"},
    )

    assert response.status_code == 401
