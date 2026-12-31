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


@pytest.mark.parametrize("recipient_email", [None, "provided@example.test"])
def test_send_notification_route_looks_up_missing_email(monkeypatch, recipient_email):
    app = create_app(
        config={"SECRET_KEY": "s" * 32, "DASHBOARD_SHARED_SECRET": "dashboard-secret"},
        dao=StubStore(),
    )
    service = app.extensions["notification_service"]
    lookups = []
    sent = []
    monkeypatch.setattr(service, "email_lookup", lambda user_id: (
        lookups.append(user_id) or "resolved@example.test"
    ))
    monkeypatch.setattr(service, "send_notification", lambda **kwargs: (
        sent.append(kwargs) or {"id": "notification-1"}
    ))
    body = json.dumps({
        "recipient_id": "student-42", "recipient_role": "student",
        "recipient_email": recipient_email,
    }).encode()

    response = app.test_client().post(
        "/send_notification/session_updated", data=body, headers=signed_headers(body),
    )

    assert response.status_code == 201
    assert lookups == (["student-42"] if recipient_email is None else [])
    assert sent[0]["recipient_email"] == (recipient_email or "resolved@example.test")


def test_send_notification_route_reports_failed_email_lookup(monkeypatch):
    from notification_svc.users_client import UserLookupError

    app = create_app(
        config={"SECRET_KEY": "s" * 32, "DASHBOARD_SHARED_SECRET": "dashboard-secret"},
        dao=StubStore(),
    )
    service = app.extensions["notification_service"]

    def failed_lookup(user_id):
        raise UserLookupError("Temporary lookup failure")

    monkeypatch.setattr(service, "email_lookup", failed_lookup)
    monkeypatch.setattr(service, "send_notification", lambda **kwargs: pytest.fail("Unexpected send"))
    body = json.dumps({"recipient_id": "student-42", "recipient_role": "student"}).encode()

    response = app.test_client().post(
        "/send_notification/session_updated", data=body, headers=signed_headers(body),
    )

    assert response.status_code == 503
    assert response.json == {"error": "Notification recipient lookup unavailable."}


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


@pytest.fixture
def batch_client():
    store = MongoNotificationDAO(collection=mongomock.MongoClient().db.notifications)
    app = create_app(
        config={"SECRET_KEY": "s" * 32, "DASHBOARD_SHARED_SECRET": "dashboard-secret"},
        dao=store,
    )
    return app.test_client(), store


def post_batch(client, data, notification_type="tutor_request_created"):
    body = json.dumps(data).encode()
    return client.post(
        f"/send_notification_batch/{notification_type}", data=body, headers=signed_headers(body)
    )


def test_batch_creates_one_notification_per_recipient_and_is_idempotent(
    batch_client, monkeypatch
):
    client, store = batch_client
    monkeypatch.setattr(
        "notification_svc.users_client.requests.get",
        lambda *args, **kwargs: pytest.fail("No email lookup is needed"),
    )
    data = {
        "batch_id": "batch-1",
        "recipient_ids": ["tutor-1", "tutor-2", "tutor-1"],
        "recipient_role": "tutor",
        "actor_id": "student-1",
        "payload": {"request_id": "request-123", "student_name": "Aisling", "module_name": "Maths"},
    }

    for _ in range(2):
        response = post_batch(client, data)
        assert response.status_code == 202
        assert response.json == {
            "succeeded": ["tutor-1", "tutor-2"], "failed": [], "conflicted": []
        }

    assert store.col.count_documents({}) == 2
    first = store.list_for_user("tutor-1")["items"][0]
    assert first["type"] == "tutor_request_created"
    assert first["actor_id"] == "student-1"
    assert first["link"] == "http://localhost:8080/requests/request-123"
    assert first["payload"]["request_id"] == "request-123"
    assert first["body"] == (
        "Aisling requested tutoring in Maths. View request here: "
        "http://localhost:8080/requests/request-123"
    )

    data["batch_id"] = "batch-2"
    assert post_batch(client, data, "session_created").status_code == 202
    assert store.unread_count("tutor-1") == 2


def test_batch_reports_partial_failure_and_can_be_retried(
    batch_client, monkeypatch
):
    from pymongo.errors import AutoReconnect

    client, store = batch_client
    save = store.save_batch_event
    failed_once = set()

    def save_with_transient_failure(event, batch_id, email):
        if event.recipient_id == "tutor-2" and not failed_once:
            failed_once.add(event.recipient_id)
            save(event, batch_id, email)
            raise AutoReconnect("temporary failure")
        return save(event, batch_id, email)

    monkeypatch.setattr(store, "save_batch_event", save_with_transient_failure)
    data = {
        "batch_id": "batch-1",
        "recipient_ids": ["tutor-1", "tutor-2"],
        "recipient_role": "tutor",
        "payload": {"request_id": "request-1"},
    }

    response = post_batch(client, data)
    assert response.status_code == 503
    assert response.json == {
        "succeeded": ["tutor-1"], "failed": ["tutor-2"], "conflicted": []
    }
    assert store.col.count_documents({}) == 2
    response = post_batch(client, data)
    assert response.status_code == 202
    assert response.json == {
        "succeeded": ["tutor-1", "tutor-2"], "failed": [], "conflicted": []
    }
    assert store.col.count_documents({}) == 2


@pytest.mark.parametrize(
    "data",
    [
        {"recipient_ids": ["tutor-1"], "recipient_role": "tutor"},
        {"batch_id": "batch-1", "recipient_ids": ["tutor-1", ""], "recipient_role": "tutor"},
        {"batch_id": "batch-1", "recipient_ids": "tutor-1", "recipient_role": "tutor"},
        {"batch_id": "batch-1", "recipient_ids": ["tutor-1"], "recipient_role": "tutor", "payload": []},
        {"batch_id": "batch-1", "recipient_ids": ["tutor-1"], "recipient_role": "tutor", "payload": {"link": "//example.test"}},
        {"batch_id": "batch-1", "recipient_ids": ["tutor-1"], "recipient_role": "tutor", "actor_id": 42},
        {"batch_id": "batch-1", "recipient_ids": ["tutor-1"]},
        {"batch_id": "batch-1", "recipient_ids": ["tutor-1"], "recipient_role": "platform_admin"},
    ],
)
def test_batch_rejects_invalid_input_without_writes(batch_client, data):
    client, store = batch_client
    assert post_batch(client, data).status_code == 400
    assert store.col.count_documents({}) == 0


@pytest.mark.parametrize("request_id", [None, "", "../other", "a/b"])
def test_tutoring_batch_requires_safe_request_id_before_writing(batch_client, request_id):
    client, store = batch_client
    data = {
        "batch_id": "batch-1",
        "recipient_ids": ["tutor-1", "tutor-2"],
        "recipient_role": "tutor",
        "payload": {"request_id": request_id},
    }
    response = post_batch(client, data)
    assert response.status_code == 400
    assert "request_id" in response.json["error"]
    assert store.col.count_documents({}) == 0


def test_batch_requires_signature_and_allows_no_recipients(batch_client):
    client, store = batch_client
    data = {
        "batch_id": "batch-1", "recipient_ids": [], "recipient_role": "tutor",
        "payload": {"request_id": "request-1"},
    }
    assert client.post("/send_notification_batch/tutor_request_created", json=data).status_code == 401
    response = post_batch(client, data)
    assert response.status_code == 202
    assert response.json == {"succeeded": [], "failed": [], "conflicted": []}
    assert post_batch(client, data, "unknown").status_code == 400
    assert store.col.count_documents({}) == 0


def test_batch_rejects_reuse_with_different_details(batch_client):
    client, store = batch_client
    data = {
        "batch_id": "batch-1", "recipient_ids": ["tutor-1"],
        "recipient_role": "tutor", "payload": {"request_id": "request-1", "module_name": "Maths"},
    }
    assert post_batch(client, data).status_code == 202
    data["payload"]["module_name"] = "Science"
    response = post_batch(client, data)
    assert response.status_code == 409
    assert response.json == {"succeeded": [], "failed": [], "conflicted": ["tutor-1"]}
    assert store.col.count_documents({}) == 1


def test_batch_email_failure_retries_without_resending_successes(batch_client, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from notification_svc.email_worker import EmailWorker

    client, store = batch_client
    sent = []
    failures = []

    def send_email(address, subject, body):
        if address == "student-2@example.test" and not failures:
            failures.append(address)
            raise OSError("Temporary SMTP failure")
        sent.append((address, subject, body))

    monkeypatch.setattr("notification_svc.email_worker.send_email_notification", send_email)
    worker = EmailWorker(store, lambda user_id: f"{user_id}@example.test")
    data = {
        "batch_id": "batch-email",
        "recipient_ids": ["student-1", "student-2"],
        "recipient_role": "student",
        "payload": {"actor_name": "Rory"},
    }
    response = post_batch(client, data, "message_new")
    assert response.status_code == 202
    assert response.json == {
        "succeeded": ["student-1", "student-2"], "failed": [], "conflicted": []
    }
    assert sent == []
    response = post_batch(client, data, "message_new")
    assert response.status_code == 202
    assert worker.process_one()
    assert worker.process_one()
    assert not worker.process_one()
    store.col.update_one(
        {"recipient_id": "student-2"},
        {"$set": {"batch_email_available_at": datetime.now(timezone.utc) - timedelta(seconds=1)}},
    )
    assert worker.process_one()
    assert not worker.process_one()
    assert [email[0] for email in sent] == ["student-1@example.test", "student-2@example.test"]
    assert store.col.count_documents({}) == 2
    assert store.col.count_documents({"batch_email_status": "sent"}) == 2
    assert post_batch(client, data, "message_new").status_code == 202
    assert not worker.process_one()
    assert len(sent) == 2


def test_batch_worker_retries_user_lookup_failure(batch_client, monkeypatch):
    from notification_svc.email_worker import EmailWorker
    from notification_svc.users_client import UserLookupError

    client, store = batch_client
    data = {"batch_id": "batch-email", "recipient_ids": ["student-1"], "recipient_role": "student"}
    assert post_batch(client, data, "message_new").status_code == 202

    def failed_lookup(user_id):
        raise UserLookupError("Temporary lookup failure")

    monkeypatch.setattr(
        "notification_svc.email_worker.send_email_notification",
        lambda *args: pytest.fail("No email should be sent without an address"),
    )
    worker = EmailWorker(store, failed_lookup)
    assert worker.process_one()
    job = store.col.find_one({"recipient_id": "student-1"})
    assert job["batch_email_status"] == "pending"
    assert job["batch_email_attempts"] == 1
    assert not worker.process_one()


def test_batch_email_in_progress_is_not_sent_twice(batch_client, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from notification_svc.email_worker import EmailWorker

    client, store = batch_client
    data = {"batch_id": "batch-email", "recipient_ids": ["student-1"], "recipient_role": "student"}
    assert post_batch(client, data, "message_new").status_code == 202
    assert store.claim_batch_email("other-worker") is not None
    sent = []
    monkeypatch.setattr("notification_svc.email_worker.send_email_notification", lambda *args: sent.append(args))
    worker = EmailWorker(store, lambda user_id: f"{user_id}@example.test")
    assert not worker.process_one()
    assert not sent
    store.col.update_one(
        {"recipient_id": "student-1"},
        {"$set": {"batch_email_lease_until": datetime.now(timezone.utc) - timedelta(seconds=1)}},
    )
    assert worker.process_one()
    assert len(sent) == 1
    assert store.col.find_one({"recipient_id": "student-1"})["batch_email_status"] == "sent"
