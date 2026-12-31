from sessions_svc.objects.SessionStatus import SessionStatus
from datetime import datetime

class Session:
    def __init__(self, sessionData: dict):
        self.id: str = sessionData['id']
        self.request_id: str = sessionData['request_id']
        self.tutorId: str = sessionData['tutorId']
        self.studentId: str = sessionData['studentId']
        self.moduleId: str = sessionData['moduleId']
        self.startTime: datetime = sessionData['startTime']
        self.endTime: datetime = sessionData['endTime']
        self.status: SessionStatus = SessionStatus(sessionData['status'])
        self.price: int = sessionData['price'] ## price in cents
        self.cancelledBy: str | None = sessionData.get('cancelledBy')  # student, tutor or admin
        self.cancelledAt: str | None = sessionData.get('cancelledAt')
        # While the student's account is under review after a chargeback: {ticketId, since, status,
        # pendingChangeAt}. status is held, then choose once they are let back in. pendingChangeAt is
        # when the tutor was told not to attend, 72 hours before.
        self.hold: dict | None = sessionData.get('hold')
        # A new time one person asked for: {proposedBy, startTime, endTime, at, insteadOfCancelling,
        # cancelAskedAt, price, tutorAccepted}. The other accepts or declines. A tutor accepting can set a
        # new price, which the student then accepts, paying any extra, or declines.
        self.reschedule: dict | None = sessionData.get('reschedule')
        # When the student first asked to cancel, which sets their refund. Earlier than cancelledAt if they
        # asked to reschedule instead and it did not happen.
        self.cancelNoticeFrom: str | None = sessionData.get('cancelNoticeFrom')
        # The reschedule paid for last, so payments can confirm it again safely.
        self.lastRepricedAt: str | None = sessionData.get('lastRepricedAt')
        # Cancelled by the student after their review. Refunded in full, as the platform held it.
        self.cancelledAfterReview: bool = bool(sessionData.get('cancelledAfterReview'))

    def to_dict(self):
        return {
            "id": self.id,
            "request_id": self.request_id,
            "tutorId": self.tutorId,
            "studentId": self.studentId,
            "moduleId": self.moduleId,
            "startTime": self.startTime,
            "endTime": self.endTime,
            "status": self.status.value,  # store the string, not the Enum
            "price": self.price,
            "cancelledBy": self.cancelledBy,
            "cancelledAt": self.cancelledAt,
            "hold": self.hold,
            "reschedule": self.reschedule,
            "cancelledAfterReview": self.cancelledAfterReview,
            "cancelNoticeFrom": self.cancelNoticeFrom,
            "lastRepricedAt": self.lastRepricedAt,
        }
