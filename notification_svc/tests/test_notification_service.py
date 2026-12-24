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
        user_id="student-42",
        message={
            "student_name": "Aisling",
            "tutor_name": "Rory",
            "session_date": "Friday",
            "session_time": "10:30",
            "link": "/sessions/session-123",
        },
        notification_type=NotificationType.SESSION_UPDATED,
        role="student",
        actor_id="tutor-7",
        group_key="session:session-123",
    )

    stored = store.col.find_one({"recipient_id": "student-42"})
    assert stored["actor_id"] == "tutor-7"
    assert stored["payload"]["student_name"] == "Aisling"
    assert "title" not in stored
    assert "body" not in stored
    assert created["title"] == "Session updated"
    assert created["body"] == (
        "The session for Aisling with Rory on Friday at 10:30 has been updated."
    )

    fetched = service.get_notifications("student-42")
    assert fetched["items"][0]["body"] == created["body"]
    assert fetched["items"][0]["actor_id"] == "tutor-7"


def test_service_rejects_notification_types_disallowed_for_role(service_and_store):
    service, store = service_and_store

    with pytest.raises(ValueError, match="No channels enabled"):
        service.send_notification(
            user_id="student-42",
            message={"payload": {}},
            notification_type=NotificationType.COLLEGE_CREATED,
            role="student",
        )

    assert store.col.count_documents({}) == 0


def test_service_includes_event_context_and_actor_name(service_and_store):
    service, store = service_and_store

    created = service.send_notification(
        user_id="admin-1",
        message={},
        notification_type=NotificationType.COLLEGE_CREATED,
        role="platform_admin",
        actor_name="Aisling",
    )

    stored = store.col.find_one({"recipient_id": "admin-1"})
    assert stored["payload"] == {"actor_name": "Aisling"}
    assert created["body"] == "College: Aisling has been added to the platform."


def test_service_rejects_non_dictionary_message(service_and_store):
    service, store = service_and_store

    with pytest.raises(ValueError, match="message must be a dictionary"):
        service.send_notification(
            user_id="student-42",
            message=[],
            notification_type=NotificationType.SESSION_UPDATED,
            role="student",
        )

    assert store.col.count_documents({}) == 0
