import hashlib
import hmac
import json

import pytest
import mongomock
import requests

from notification_svc import create_app
from notification_svc.notification_service import NotificationService
from notification_svc.notifications_dao.mongo_notification_dao import MongoNotificationDAO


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


def test_create_app_configures_notification_public_base_url():
    app = create_app(
        config={
            "SECRET_KEY": "s" * 32,
            "PUBLIC_BASE_URL": "https://tutor.example.test",
        },
        dao=StubStore(),
    )

    assert (
        app.extensions["notification_service"].public_base_url
        == "https://tutor.example.test/"
    )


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


def test_read_state_routes_require_path_bound_signatures_and_are_recipient_scoped():
    store = MongoNotificationDAO(collection=mongomock.MongoClient().db.notifications)
    app = create_app(
        config={"SECRET_KEY": "s" * 32, "DASHBOARD_SHARED_SECRET": "dashboard-secret"},
        dao=store,
    )
    store.create_many(["student-1", "student-2"], "session_created", "Session")
    client = app.test_client()

    def headers(method, path):
        body = f"{method}:{path}".encode()
        return {"X-Dashboard-Signature": hmac.new(
            b"dashboard-secret", body, hashlib.sha256
        ).hexdigest()}

    count_path = "/user_notifications/student-1/unread_count"
    read_path = "/user_notifications/student-1/read"
    list_path = "/user_notifications/student-1"
    assert client.get(list_path).status_code == 401
    assert client.get(count_path).status_code == 401
    assert client.post(read_path).status_code == 401
    assert client.get(count_path, headers=headers("GET", list_path)).status_code == 401
    assert client.post(read_path, headers=headers("GET", read_path)).status_code == 401
    assert client.get(count_path, headers=headers("GET", count_path)).json == {"count": 1}
    assert client.post(read_path, headers=headers("POST", read_path)).json == {"marked": 1}
    assert client.post(read_path, headers=headers("POST", read_path)).json == {"marked": 0}
    assert client.get(count_path, headers=headers("GET", count_path)).json == {"count": 0}
    assert client.get(list_path, headers=headers("GET", list_path)).json["items"][0]["read_at"]
    assert store.unread_count("student-2") == 1


def test_new_message_endpoint_resolves_user_and_sends_email(monkeypatch):
    app = create_app(
        config={
            "SECRET_KEY": "s" * 32,
            "DASHBOARD_SHARED_SECRET": "dashboard-secret",
            "USERS_API_URL": "http://users-svc",
            "NOTIFICATION_USER_LOOKUP_TOKEN": "lookup-secret",
        },
        dao=MongoNotificationDAO(collection=mongomock.MongoClient().db.notifications),
    )
    lookups = []
    emails = []

    class Response:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"email": "recipient@example.test"}

    def get_user(url, **kwargs):
        lookups.append((url, kwargs))
        return Response()

    monkeypatch.setattr("notification_svc.users_client.requests.get", get_user)
    monkeypatch.setattr(
        "notification_svc.notification_service.send_email_notification",
        lambda *args: emails.append(args),
    )
    body = json.dumps({
        "recipient_id": "student-42",
        "recipient_role": "student",
        "actor_id": "tutor-7",
        "payload": {"actor_name": "Rory"},
    }).encode()
    response = app.test_client().post(
        "/send_notification/message_new", data=body, headers=signed_headers(body)
    )

    assert response.status_code == 201
    assert response.json["recipient_id"] == "student-42"
    assert response.json["link"] == "http://localhost:8080/messages"
    assert app.extensions["notification_dao"].unread_count("student-42") == 1
    assert emails == [
        (
            "recipient@example.test",
            "New message",
            "Rory sent you a message: http://localhost:8080/messages",
        )
    ]
    assert lookups == [(
        "http://users-svc/internal/users/student-42/notification-email",
        {
            "headers": {"X-Notification-User-Lookup-Token": "lookup-secret"},
            "timeout": 5,
            "allow_redirects": False,
        },
    )]


def test_new_message_returns_503_if_lookup_is_not_configured():
    app = create_app(
        config={
            "SECRET_KEY": "s" * 32,
            "DASHBOARD_SHARED_SECRET": "dashboard-secret",
            "NOTIFICATION_USER_LOOKUP_TOKEN": "",
        },
        dao=MongoNotificationDAO(collection=mongomock.MongoClient().db.notifications),
    )
    body = json.dumps({"recipient_id": "student-42", "recipient_role": "student"}).encode()
    response = app.test_client().post(
        "/send_notification/message_new", data=body, headers=signed_headers(body)
    )
    assert response.status_code == 503
    assert app.extensions["notification_dao"].unread_count("student-42") == 0


@pytest.mark.parametrize("lookup_result", ["timeout", "invalid_response"])
def test_new_message_returns_503_when_user_lookup_fails(monkeypatch, lookup_result):
    app = create_app(
        config={
            "SECRET_KEY": "s" * 32,
            "DASHBOARD_SHARED_SECRET": "dashboard-secret",
            "NOTIFICATION_USER_LOOKUP_TOKEN": "lookup-secret",
        },
        dao=MongoNotificationDAO(collection=mongomock.MongoClient().db.notifications),
    )

    def get_user(*args, **kwargs):
        if lookup_result == "timeout":
            raise requests.Timeout()
        return type("Response", (), {
            "status_code": 200,
            "raise_for_status": lambda self: None,
            "json": lambda self: {"email": ""},
        })()

    monkeypatch.setattr("notification_svc.users_client.requests.get", get_user)
    body = json.dumps({"recipient_id": "student-42", "recipient_role": "student"}).encode()
    response = app.test_client().post(
        "/send_notification/message_new", data=body, headers=signed_headers(body)
    )
    assert response.status_code == 503
    assert app.extensions["notification_dao"].unread_count("student-42") == 0
