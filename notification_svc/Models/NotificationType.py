from enum import StrEnum


class NotificationType(StrEnum):
    BECOME_TUTOR_REQUEST = "become_tutor_request_created"
    TUTOR_REQUEST_APPROVED = "become_tutor_request_approved"
    SESSION_CREATED = "session_created"
    SESSION_UPDATED = "session_updated"
    SESSION_CANCELED = "session_canceled"
    SESSION_REMINDER = "session_reminder"
    NEW_MESSAGE = "message_new"
    TUTORING_REQUEST = "tutor_request_created"
    TUTORING_REQUEST_PROPOSAL = "tutor_request_proposal"
    TUTORING_REQUEST_PROPOSAL_ACCEPTED = "tutor_request_proposal_accepted"
    TICKET_CREATED = "ticket_created"
    COLLEGE_CREATED = "college_created"
