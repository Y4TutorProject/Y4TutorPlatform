"""Proposal model representing a tutor's proposal for a student's request.

Attributes:
    id, requestId, tutorId
status: Pending, Accepted, Rejected, Withdrawn
createdAt, updatedAt (ISO 8601 UTC strings)
    """
from student_request_svc.models.timestamps import utc_now


class Proposal:
    def __init__(self, id, requestId, tutorId, status="Pending", createdAt=None, updatedAt=None):
        self.id = id
        self.requestId = requestId
        self.tutorId = tutorId
        self.status = status
        self.createdAt = createdAt or utc_now()
        self.updatedAt = updatedAt or self.createdAt

    def to_dict(self):
        return {
            "id": self.id,
            "requestId": self.requestId,
            "tutorId": self.tutorId,
            "status": self.status,
            "createdAt": self.createdAt,
            "updatedAt": self.updatedAt
        }