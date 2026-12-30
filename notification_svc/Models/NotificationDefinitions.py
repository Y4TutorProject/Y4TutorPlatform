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
        "{student_name} requested tutoring in {module_name}. View request here: {link}",
        frozenset({"student", "tutor", "lecturer", "college_admin"}),
        link="/requests/{request_id}",
    ),
    NotificationType.TUTORING_REQUEST_PROPOSAL: NotificationDefinition(
        "Tutoring proposal received",
        "{tutor_name} proposed a tutoring session for your request {request_id}. View proposal here: {link}",
        frozenset({"student", "tutor"}),
        link="/requests/{request_id}",
        email=True,
    ),
    NotificationType.TUTORING_REQUEST_PROPOSAL_ACCEPTED: NotificationDefinition(
        "Tutoring proposal accepted",
        "{student_name} accepted your tutoring proposal for {module_name}.",
        frozenset({"student", "tutor"}),
    ),
    NotificationType.COLLEGE_CREATED: NotificationDefinition(
        "New college created",
        "College: {actor_name} has been added to the platform.",
        frozenset({"platform_admin"}),
    ),
    NotificationType.TICKET_UPDATED: NotificationDefinition(
        "Ticket updated",
        "An update has been made to your ticket. View more information here: {link}",
        frozenset({"student"}),
    ),
    NotificationType.REVIEW_REQUESTED: NotificationDefinition(
        "Review your session",
        "How did your session on {session_date} go? You can leave a review until {closes_on}.",
        frozenset({"student", "tutor"}),
        role_bodies={
            "student": "How did your session on {session_date} go? You can review and tip your tutor until {closes_on}.",
            "tutor": "How did your session on {session_date} go? You can review your student until {closes_on}.",
        },
        link="/dashboard#sessions", 
    ),
        NotificationType.REVIEW_RECEIVED: NotificationDefinition(
        "New review",
        "You got a new review: {rating} out of 5.",
        frozenset({"student", "tutor"}),
        link="/account#profile-reviews",
    ),
    NotificationType.PAYMENT_RECEIVED: NotificationDefinition(
        "Session booked",
        "A student paid {amount} for your session on {session_date} at {session_time}.",
        frozenset({"tutor"}),
        link="/dashboard#sessions",
    ),
    NotificationType.TIP_RECEIVED: NotificationDefinition(
        "You got a tip",
        "A student tipped you {amount} for your session on {session_date}.",
        frozenset({"tutor"}),
        link="/dashboard#payouts",
    ),
    NotificationType.REFUND_ISSUED: NotificationDefinition(
        "Refund issued",
        "{amount} has been refunded for your session on {session_date}. It can take 5 to 10 days to reach your account.",
        frozenset({"student"}),
        email=True,
        link="/dashboard#sessions",
    ),
    NotificationType.PAYOUT_SENT: NotificationDefinition(
        "Payout sent",
        "{amount} is on its way to your bank account.",
        frozenset({"tutor"}),
        email=True,
        link="/dashboard#payouts",
    ),

}

DEFAULT_PAYLOAD_VALUES = {
    "student_name": "A student",
    "tutor_name": "a tutor",
    "session_date": "a date to be confirmed",
    "session_time": "a time to be confirmed",
    "module_name": "the selected module",
    "actor_name": "Someone",
    "user_name": "A user",
    "college_name": "A college",
    "link": "Open the app to view it",
    "module": "",
    "amount": "the amount",
    "rating": "a",
    "closes_on": "the review deadline"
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
    if (
        NotificationType(notification_type) in {
            NotificationType.TUTORING_REQUEST,
            NotificationType.TUTORING_REQUEST_PROPOSAL,
            NotificationType.TUTORING_REQUEST_PROPOSAL_ACCEPTED,
        }
        and not payload.get("module_name")
        and payload.get("subject")
    ):
        values["module_name"] = payload["subject"]
    recipient_role = payload.get("recipient_role")
    body = (
        definition.role_bodies.get(recipient_role, definition.body)
        if isinstance(recipient_role, str)
        else definition.body
    )
    return definition.title.format_map(values), body.format_map(values)
