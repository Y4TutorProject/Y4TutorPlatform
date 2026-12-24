# from notification_svc.Models.NotificationType import NotificationType

from notification_svc.Models.NotificationType import NotificationType

# format: (title, body)

NOTIFICATION_TEMPLATES = {
    NotificationType.BECOME_TUTOR_REQUEST: (
        "New tutor application",
        "{student_name} has requested to become a tutor.",
    ),
    NotificationType.TUTOR_REQUEST_APPROVED: (
        "Tutor application approved",
        "Your request to become a tutor has been approved.",
    ),
    NotificationType.SESSION_CREATED: (
        "New session created",
        "A new session has been created for {student_name} with {tutor_name} "
        "on {session_date} at {session_time}.",
    ),
    NotificationType.SESSION_UPDATED: (
        "Session updated",
        "The session for {student_name} with {tutor_name} on {session_date} "
        "at {session_time} has been updated.",
    ),
    NotificationType.SESSION_CANCELED: (
        "Session canceled",
        "The session for {student_name} with {tutor_name} on {session_date} "
        "at {session_time} has been canceled.",
    ),
    NotificationType.SESSION_REMINDER: (
        "Upcoming session",
        "Reminder: the session for {student_name} with {tutor_name} is on "
        "{session_date} at {session_time}.",
    ),
    NotificationType.NEW_MESSAGE: (
        "New message",
        "{sender_name} sent you a message.",
    ),
    NotificationType.TUTORING_REQUEST: (
        "New tutoring request",
        "{student_name} requested tutoring in {subject}.",
    ),
    NotificationType.TUTORING_REQUEST_PROPOSAL: (
        "Tutoring proposal received",
        "{tutor_name} proposed a tutoring session for {subject} on "
        "{session_date} at {session_time}.",
    ),
    NotificationType.TUTORING_REQUEST_PROPOSAL_ACCEPTED: (
        "Tutoring proposal accepted",
        "{student_name} accepted your tutoring proposal for {subject}.",
    ),
    NotificationType.TICKET_CREATED: (
        "New ticket created",
        "A new ticket has been created by {actor_name}. Please review and respond.",
    ),
    NotificationType.COLLEGE_CREATED: (
        "New college created",
        "College: {actor_name} has been added to the platform.",
    ),
}

DEFAULT_PAYLOAD_VALUES = {
    "student_name": "A student",
    "tutor_name": "a tutor",
    "session_date": "a date to be confirmed",
    "session_time": "a time to be confirmed",
    "sender_name": "Someone",
    "subject": "the selected subject",
    "actor_name": "Someone",
    "user_name": "A user",
    "college_name": "A college",
}


def build_notification_content(
    notification_type: NotificationType | str,
    payload: dict | None = None,
) -> tuple[str, str]:
    """Build a display title and body, using payload values when available.

    Returns a tuple of (title, body). Raises ValueError if notification_type is not supported.
    """
    try:
        notification_type = NotificationType(notification_type)
    except (TypeError, ValueError) as error:
        raise ValueError("notification_type is not supported") from error

    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dictionary")

    template = NOTIFICATION_TEMPLATES.get(notification_type)
    if template is None:
        raise ValueError(f"No notification template for {notification_type.value}")

    values = dict(DEFAULT_PAYLOAD_VALUES)
    values.update(
        {
            key: value
            for key, value in payload.items()
            if value is not None and value != ""
        }
    )
    title, body = template
    return title.format_map(values), body.format_map(values)


