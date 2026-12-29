import pytest

from notification_svc.Models.NotificationDefinitions import (
    NOTIFICATION_DEFINITIONS,
    build_notification_content,
)
from notification_svc.Models.NotificationType import NotificationType


def test_every_notification_type_has_a_usable_template():
    assert set(NOTIFICATION_DEFINITIONS) == set(NotificationType)

    for notification_type in NotificationType:
        title, body = build_notification_content(notification_type)
        assert title
        assert body
        assert "{" not in title
        assert "{" not in body


def test_payload_values_are_used_and_missing_values_have_defaults():
    title, body = build_notification_content(
        NotificationType.SESSION_CREATED,
        {
            "student_name": "Aisling",
            "tutor_name": "Rory",
            "session_date": "Friday",
            "session_time": "10:30",
        },
    )

    assert title == "New session created"
    assert body == (
        "Someone has created a new session for Aisling with Rory on Friday at 10:30."
    )

    _, fallback_body = build_notification_content(NotificationType.SESSION_CREATED)
    assert "A student" in fallback_body
    assert "a tutor" in fallback_body
    assert "a date to be confirmed" in fallback_body


def test_unknown_type_and_non_object_payload_are_rejected():
    with pytest.raises(ValueError, match="not supported"):
        build_notification_content("unknown.type")
    with pytest.raises(ValueError, match="payload"):
        build_notification_content(NotificationType.NEW_MESSAGE, [])


@pytest.mark.parametrize(
    "notification_type",
    [
        NotificationType.TUTORING_REQUEST,
        NotificationType.TUTORING_REQUEST_PROPOSAL,
        NotificationType.TUTORING_REQUEST_PROPOSAL_ACCEPTED,
    ],
)
def test_tutoring_notifications_use_module_name_and_preserve_legacy_subject(notification_type):
    _, body = build_notification_content(
        notification_type,
        {"module_name": "Maths", "subject": "Old subject"},
    )
    assert "Maths" in body
    assert "Old subject" not in body

    _, legacy_body = build_notification_content(
        notification_type, {"subject": "Physics"}
    )
    assert "Physics" in legacy_body
