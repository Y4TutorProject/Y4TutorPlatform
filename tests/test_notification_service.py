import mongomock
import pytest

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


def test_new_message_saves_in_app_without_email(service_and_store, monkeypatch):
    service, store = service_and_store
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
    assert store.unread_count("student-42") == 1
    assert sent_emails == []


def test_new_message_channel_is_in_app_only():
    from notification_svc.Models.NotificationDefinitions import channels_for

    assert channels_for("student", NotificationType.NEW_MESSAGE) == ("center",)
