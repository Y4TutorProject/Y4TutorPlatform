from notification_svc.Models.NotificationType import NotificationType


POLICY_NOTIFICATION_MAPPING = {
    "student": {
        NotificationType.SESSION_CREATED: ["center"],
        NotificationType.SESSION_UPDATED: ["center"],
        NotificationType.SESSION_CANCELED: ["center"],
        NotificationType.SESSION_REMINDER: ["center"],
        NotificationType.NEW_MESSAGE: ["center"],
        NotificationType.TUTORING_REQUEST: ["center"],
        NotificationType.TUTORING_REQUEST_PROPOSAL: ["center"],
        NotificationType.TUTORING_REQUEST_PROPOSAL_ACCEPTED: ["center"],
        NotificationType.TICKET_CREATED: ["center"]
    },
    "tutor": {
        NotificationType.BECOME_TUTOR_REQUEST: ["center"],
        NotificationType.TUTOR_REQUEST_APPROVED: ["center"],
        NotificationType.TUTORING_REQUEST: ["center"],
        NotificationType.TUTORING_REQUEST_PROPOSAL: ["center"],
        NotificationType.TUTORING_REQUEST_PROPOSAL_ACCEPTED: ["center"],
        NotificationType.SESSION_CREATED: ["center"],
        NotificationType.SESSION_UPDATED: ["center"],
        NotificationType.SESSION_CANCELED: ["center"],
        NotificationType.SESSION_REMINDER: ["center"],
        NotificationType.NEW_MESSAGE: ["center"]
    },
    "lecturer": {
        NotificationType.BECOME_TUTOR_REQUEST: ["center"],
        NotificationType.TUTORING_REQUEST: ["center"]
    },
    "college_admin": {
        NotificationType.BECOME_TUTOR_REQUEST: ["center"],
        NotificationType.TUTOR_REQUEST_APPROVED: ["center"],
        NotificationType.TUTORING_REQUEST: ["center"],
        NotificationType.TICKET_CREATED: ["center"],
    },
     "platform_admin": {
        NotificationType.TICKET_CREATED: ["center"],
        NotificationType.COLLEGE_CREATED: ["center"]
     }
}


def channels_for(recipient_role: str, notification_type: NotificationType) -> tuple[str, ...]:
    """Return the channels enabled for this role and notification type. e.g. ("center", "email")."""
    try:
        notification_type = NotificationType(notification_type)
    except (TypeError, ValueError):
        return ()
    recipient_role = getattr(recipient_role, "value", recipient_role)
    return tuple(POLICY_NOTIFICATION_MAPPING.get(recipient_role, {}).get(notification_type, ()))

