import mongomock
import pytest

from notification_svc.Models.NotificationEvent import NotificationEvent
from notification_svc.Models.NotificationPolicy import channels_for
from notification_svc.Models.NotificationType import NotificationType
from notification_svc.Objects.Notification import Notification
from notification_svc.notifications_dao.mongo_notification_dao import MongoNotificationDAO


@pytest.fixture
def store():
    collection = mongomock.MongoClient().notifications_db.notifications
    dao = MongoNotificationDAO(collection=collection)
    dao.ensure_indexes()
    return dao


def test_create_many_deduplicates_recipients_and_supports_unread_operations(store):
    created = store.create_many(
        ["student-1", "student-1", "student-2"],
        NotificationType.SESSION_CREATED,
        "Session booked",
        payload={"session_id": "session-1"},
    )

    assert len(created) == 2
    assert created[0]["read_at"] is None
    assert Notification.from_document(created[0]).is_read is False
    assert store.unread_count("student-1") == 1
    assert store.list_for_user("student-1", unread_only=True)["total"] == 1

    assert store.mark_read(created[0]["id"], "student-2") is False
    assert store.mark_read(created[0]["id"], "student-1") is True
    assert store.unread_count("student-1") == 0
    assert store.get(created[0]["id"])["read_at"] is not None


def test_grouped_events_increment_unread_count_and_start_new_after_read(store):
    first = NotificationEvent(
        event_id="event-1",
        notification_type=NotificationType.SESSION_REMINDER,
        recipient_id="student-1",
        recipient_role="student",
        group_key="session-1",
    )
    second = NotificationEvent(
        event_id="event-2",
        notification_type=NotificationType.SESSION_REMINDER,
        recipient_id="student-1",
        recipient_role="student",
        group_key="session-1",
    )

    notification = store.save_event(first)
    grouped = store.save_event(second)
    assert grouped["id"] == notification["id"]
    assert grouped["count"] == 2
    assert grouped["event_id"] == "event-2"
    assert channels_for("student", NotificationType.SESSION_REMINDER) == ("center",)
    assert channels_for("student", NotificationType.COLLEGE_CREATED) == ()

    assert store.mark_read(notification["id"], "student-1") is True
    later = store.save_event(
        NotificationEvent(
            event_id="event-3",
            notification_type=NotificationType.SESSION_REMINDER,
            recipient_id="student-1",
            recipient_role="student",
            group_key="session-1",
        )
    )
    assert later["id"] != notification["id"]
    assert later["count"] == 1


def test_pagination_and_mark_all_read_are_recipient_scoped(store):
    store.create_many(
        ["student-1", "student-2"],
        NotificationType.TUTORING_REQUEST,
        "New tutoring request",
    )
    store.create_many(
        ["student-1"],
        NotificationType.NEW_MESSAGE,
        "New message",
    )

    page = store.list_for_user("student-1", page=1, per_page=1)
    assert page["total"] == 2
    assert page["has_next"] is True
    assert len(page["items"]) == 1
    assert store.mark_all_read("student-1") == 2
    assert store.unread_count("student-1") == 0
    assert store.unread_count("student-2") == 1
    with pytest.raises(ValueError):
        store.list_for_user("student-1", page=0)


def test_notification_model_rejects_unknown_type():
    with pytest.raises(ValueError):
        Notification(
            recipient_id="student-1",
            notification_type="not-a-notification",
            title="Unknown",
        )


def test_create_many_rejects_invalid_data_without_writing(store):
    with pytest.raises(ValueError):
        store.create_many(["student-1"], "unknown.type", "Unknown")
    with pytest.raises(ValueError):
        store.create_many(["student-1"], NotificationType.NEW_MESSAGE, "Message", payload=[])
    assert store.col.count_documents({}) == 0
