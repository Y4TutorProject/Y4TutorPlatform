from enum import StrEnum


class NotificationType(StrEnum):
    BECOME_TUTOR_REQUEST = "become_tutor_request.created"
    TUTOR_REQUEST_APPROVED = "become_tutor_request.approved"
    SESSION_CREATED = "session.created"
    SESSION_UPDATED = "session.updated"
    SESSION_CANCELED = "session.canceled"
    SESSION_REMINDER = "session.reminder"
    NEW_MESSAGE = "message.new"
    TUTORING_REQUEST = "tutor_request.created"
    TUTORING_REQUEST_PROPOSAL = "tutor_request.proposal"
    TUTORING_REQUEST_PROPOSAL_ACCEPTED = "tutor_request.proposal.accepted"
    TICKET_CREATED = "ticket.created"
    COLLEGE_CREATED = "college.created"
