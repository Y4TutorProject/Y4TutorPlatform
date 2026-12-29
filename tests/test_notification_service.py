from dataclasses import replace

import mongomock
import pytest

from notification_svc.Models.NotificationDefinitions import NOTIFICATION_DEFINITIONS
from notification_svc.Models.NotificationType import NotificationType
from notification_svc.notification_service import NotificationService
from notification_svc.notifications_dao.mongo_notification_dao import MongoNotificationDAO


@pytest.fixture
def service_and_store():
    collection = mongomock.MongoClient().notifications_db.notifications
    store = MongoNotificationDAO(collection=collection)
    store.ensure_indexes()
    return NotificationService(store), store


def test_service_persists_actor_and_payload_but_renders_text_when_fetched(
    service_and_store,
):
    service, store = service_and_store

    created = service.send_notification(
        recipient_id="student-42",
        payload={
            "student_name": "Aisling",
            "tutor_name": "Rory",
            "session_date": "Friday",
            "session_time": "10:30",
            "link": "/sessions/session-123",
        },
        notification_type=NotificationType.SESSION_UPDATED,
        recipient_role="student",
        actor_id="tutor-7",
    )

    stored = store.col.find_one({"recipient_id": "student-42"})
    assert stored["actor_id"] == "tutor-7"
    assert stored["payload"]["student_name"] == "Aisling"
    assert created["link"] == "http://localhost:8080/sessions/session-123"
    assert "title" not in stored
    assert "body" not in stored
    assert created["title"] == "Session updated"
    assert created["body"] == (
        "Someone has updated the session for Aisling with Rory on Friday at 10:30."
    )

    fetched = service.get_notifications("student-42")
    assert fetched["items"][0]["body"] == created["body"]
    assert fetched["items"][0]["actor_id"] == "tutor-7"


def test_service_rejects_notification_types_disallowed_for_role(service_and_store):
    service, store = service_and_store

    with pytest.raises(ValueError, match="No channels enabled"):
        service.send_notification(
            recipient_id="student-42",
            payload={},
            notification_type=NotificationType.COLLEGE_CREATED,
            recipient_role="student",
        )

    assert store.col.count_documents({}) == 0


def test_service_includes_event_context_and_actor_name(service_and_store):
    service, store = service_and_store

    created = service.send_notification(
        recipient_id="admin-1",
        payload={"actor_name": "Aisling"},
        notification_type=NotificationType.COLLEGE_CREATED,
        recipient_role="platform_admin",
    )

    stored = store.col.find_one({"recipient_id": "admin-1"})
    assert stored["payload"] == {"actor_name": "Aisling"}
    assert created["body"] == "College: Aisling has been added to the platform."


def test_service_rejects_non_dictionary_message(service_and_store):
    service, store = service_and_store

    with pytest.raises(ValueError, match="payload must be a dictionary"):
        service.send_notification(
            recipient_id="student-42",
            payload=[],
            notification_type=NotificationType.SESSION_UPDATED,
            recipient_role="student",
        )

    assert store.col.count_documents({}) == 0


def test_new_message_resolves_email_and_sends_both_channels(service_and_store, monkeypatch):
    service, store = service_and_store
    requested_ids = []
    service.email_lookup = lambda user_id: (
        requested_ids.append(user_id) or "student@example.test"
    )
    sent_emails = []
    monkeypatch.setattr(
        "notification_svc.notification_service.send_email_notification",
        lambda recipient, subject, body: sent_emails.append(
            (recipient, subject, body)
        ),
    )

    created = service.send_notification(
        notification_type=NotificationType.NEW_MESSAGE,
        recipient_id="student-42",
        recipient_role="student",
        payload={"actor_name": "Rory"},
    )

    assert created["recipient_id"] == "student-42"
    assert created["link"] == "http://localhost:8080/messages"
    assert created["body"] == "Rory sent you a message: http://localhost:8080/messages"
    assert store.unread_count("student-42") == 1
    assert requested_ids == ["student-42"]
    assert sent_emails == [
        (
            "student@example.test",
            "New message",
            "Rory sent you a message: http://localhost:8080/messages",
        )
    ]


def test_new_message_ignores_supplied_link_and_uses_configured_base_url(
    service_and_store, monkeypatch
):
    service, store = service_and_store
    service.public_base_url = "https://tutor.example.test/"
    emails = []
    monkeypatch.setattr(
        "notification_svc.notification_service.send_email_notification",
        lambda *args: emails.append(args),
    )

    created = service.send_notification(
        notification_type=NotificationType.NEW_MESSAGE,
        recipient_id="student-42",
        recipient_role="student",
        recipient_email="student@example.test",
        payload={"actor_name": "Rory", "link": "/somewhere-else"},
    )

    expected_link = "https://tutor.example.test/messages"
    assert created["link"] == expected_link
    stored = store.list_for_user("student-42")["items"][0]
    assert stored["link"] == expected_link
    assert "link" not in stored["payload"]
    assert emails == [
        ("student@example.test", "New message", f"Rory sent you a message: {expected_link}")
    ]


def test_definition_link_takes_precedence_for_other_notification_types(
    service_and_store, monkeypatch
):
    service, _ = service_and_store
    notification_type = NotificationType.SESSION_UPDATED
    monkeypatch.setitem(
        NOTIFICATION_DEFINITIONS,
        notification_type,
        replace(NOTIFICATION_DEFINITIONS[notification_type], link="/sessions"),
    )

    created = service.send_notification(
        notification_type=notification_type,
        recipient_id="student-42",
        recipient_role="student",
        payload={"link": "/somewhere-else"},
    )

    assert created["link"] == "http://localhost:8080/sessions"


def test_tutoring_request_link_resolves_request_id_for_single_notification(service_and_store):
    service, store = service_and_store
    result = service.send_notification(
        notification_type=NotificationType.TUTORING_REQUEST,
        recipient_id="tutor-1",
        recipient_role="tutor",
        payload={"request_id": "request-123", "link": "/wrong"},
    )

    assert result["link"] == "http://localhost:8080/requests/request-123"
    assert result["payload"]["request_id"] == "request-123"
    assert store.list_for_user("tutor-1")["items"][0]["link"] == result["link"]


@pytest.mark.parametrize("request_id", [None, "", " ", 123, "../other", "a/b", "a?b", "%2f"])
def test_tutoring_request_rejects_missing_or_unsafe_request_ids(service_and_store, request_id):
    service, store = service_and_store
    with pytest.raises(ValueError, match="request_id"):
        service.send_notification(
            notification_type=NotificationType.TUTORING_REQUEST,
            recipient_id="tutor-1",
            recipient_role="tutor",
            payload={"request_id": request_id},
        )
    assert store.col.count_documents({}) == 0


def test_email_lookup_failure_does_not_save_notification(service_and_store):
    from notification_svc.users_client import UserLookupError

    service, store = service_and_store

    def failed_lookup(user_id):
        raise UserLookupError("User lookup failed.")

    service.email_lookup = failed_lookup
    with pytest.raises(UserLookupError):
        service.send_notification(
            notification_type=NotificationType.NEW_MESSAGE,
            recipient_id="student-42",
            recipient_role="student",
        )
    assert store.unread_count("student-42") == 0
