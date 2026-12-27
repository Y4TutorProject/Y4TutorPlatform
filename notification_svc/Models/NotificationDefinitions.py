from dataclasses import dataclass

from .NotificationType import NotificationType


@dataclass(frozen=True)
class NotificationDefinition:
    title: str
    body: str
    roles: frozenset[str]
    in_app: bool = True
    email: bool = False
    link: str | None = None


NOTIFICATION_DEFINITIONS = {
    NotificationType.BECOME_TUTOR_REQUEST: NotificationDefinition(
        "New tutor application",
        "{actor_name} has requested to become a tutor.",
        frozenset({"tutor", "lecturer", "college_admin"}),
    ),
    NotificationType.TUTOR_REQUEST_APPROVED: NotificationDefinition(
        "Tutor application approved",
        "Your request to become a tutor has been approved.",
        frozenset({"tutor", "college_admin"}),
    ),
    NotificationType.SESSION_CREATED: NotificationDefinition(
        "New session created",
        "{actor_name} has created a new session for {student_name} with {tutor_name} "
        "on {session_date} at {session_time}.",
        frozenset({"student", "tutor"}),
    ),
    NotificationType.SESSION_UPDATED: NotificationDefinition(
        "Session updated",
        "{actor_name} has updated the session for {student_name} with {tutor_name} on {session_date} "
        "at {session_time}.",
        frozenset({"student", "tutor"}),
    ),
    NotificationType.SESSION_CANCELED: NotificationDefinition(
        "Session canceled",
        "{actor_name} has canceled the session for {student_name} with {tutor_name} on {session_date} "
        "at {session_time}.",
        frozenset({"student", "tutor"}),
    ),
    NotificationType.SESSION_REMINDER: NotificationDefinition(
        "Upcoming session",
        "Reminder: the session for {student_name} with {tutor_name} is on "
        "{session_date} at {session_time}.",
        frozenset({"student", "tutor"}),
    ),
    NotificationType.NEW_MESSAGE: NotificationDefinition(
        "New message",
        "{actor_name} sent you a message: {link}",
        frozenset({"student", "tutor"}),
        email=True,
        link="/messages",
    ),
    NotificationType.TUTORING_REQUEST: NotificationDefinition(
        "New tutoring request",
        "{student_name} requested tutoring in {subject}.",
        frozenset({"student", "tutor", "lecturer", "college_admin"}),
    ),
    NotificationType.TUTORING_REQUEST_PROPOSAL: NotificationDefinition(
        "Tutoring proposal received",
        "{tutor_name} proposed a tutoring session for {subject} on "
        "{session_date} at {session_time}.",
        frozenset({"student", "tutor"}),
    ),
    NotificationType.TUTORING_REQUEST_PROPOSAL_ACCEPTED: NotificationDefinition(
        "Tutoring proposal accepted",
        "{student_name} accepted your tutoring proposal for {subject}.",
        frozenset({"student", "tutor"}),
    ),
    NotificationType.TICKET_CREATED: NotificationDefinition(
        "New ticket created",
        "A new ticket has been created by {actor_name}. Please review and respond.",
        frozenset({"student", "college_admin", "platform_admin"}),
    ),
    NotificationType.COLLEGE_CREATED: NotificationDefinition(
        "New college created",
        "College: {actor_name} has been added to the platform.",
        frozenset({"platform_admin"}),
    ),
}

DEFAULT_PAYLOAD_VALUES = {
    "student_name": "A student",
    "tutor_name": "a tutor",
    "session_date": "a date to be confirmed",
    "session_time": "a time to be confirmed",
    "subject": "the selected subject",
    "actor_name": "Someone",
    "user_name": "A user",
    "college_name": "A college",
    "link": "Open the app to view it",
}


def definition_for(notification_type: NotificationType | str) -> NotificationDefinition:
    try:
        normalized_type = NotificationType(notification_type)
    except (TypeError, ValueError) as error:
        raise ValueError("notification_type is not supported") from error
    return NOTIFICATION_DEFINITIONS[normalized_type]


def channels_for(
    recipient_role: str,
    notification_type: NotificationType | str,
) -> tuple[str, ...]:
    try:
        definition = definition_for(notification_type)
    except ValueError:
        return ()
    recipient_role = getattr(recipient_role, "value", recipient_role)
    if recipient_role not in definition.roles:
        return ()
    channels = []
    if definition.in_app:
        channels.append("center")
    if definition.email:
        channels.append("email")
    return tuple(channels)


def build_notification_content(
    notification_type: NotificationType | str,
    payload: dict | None = None,
) -> tuple[str, str]:
    """ formats the title and body of a notification using its type and payload.

    Args:
        notification_type (NotificationType | str): The type of notification to format.
        payload (dict | None, optional): The payload to use for formatting . Defaults to None.

    Raises:
        ValueError: If the notification type is not supported or the payload is not a dictionary.

    Returns:
        tuple[str, str]: The formatted title and body of the notification.
    """
    definition = definition_for(notification_type)
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dictionary")

    values = dict(DEFAULT_PAYLOAD_VALUES)
    values.update(
        {
            key: value
            for key, value in payload.items()
            if value is not None and value != ""
        }
    )
    return definition.title.format_map(values), definition.body.format_map(values)
