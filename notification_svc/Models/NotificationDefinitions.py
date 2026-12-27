from dataclasses import dataclass, field

from .NotificationType import NotificationType


@dataclass(frozen=True)
class NotificationDefinition:
    title: str
    body: str
    roles: frozenset[str]
    role_bodies: dict[str, str] = field(default_factory=dict)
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
        "Your request to tutor {module} has been approved!",
        frozenset({"tutor"}),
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
        role_bodies={
            "student": "Your ticket has been successfully created and will be acted on soon."
        },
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
    "module": "",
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
    """
    Determine the delivery channels for a given recipient role and notification type.

    Args:
        recipient_role: The role of the recipient user.
        notification_type: Supported value from ``NotificationType``.

    Returns:
        A tuple of enabled channels, e.g., ("center", "email"). Returns an empty tuple if no channels are enabled.
    """
    try:
        definition = definition_for(notification_type)
    except ValueError:
        return ()
    recipient_role = getattr(recipient_role, "value", recipient_role)
    if recipient_role not in definition.roles:
        return ()
    channels = ["center"]
    if definition.email:
        channels.append("email")
    return tuple(channels)


def build_notification_content(
    notification_type: NotificationType | str,
    payload: dict | None = None,
) -> tuple[str, str]:
    """Format a notification's title and body from its type and payload."""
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
    recipient_role = payload.get("recipient_role")
    body = (
        definition.role_bodies.get(recipient_role, definition.body)
        if isinstance(recipient_role, str)
        else definition.body
    )
    return definition.title.format_map(values), body.format_map(values)
