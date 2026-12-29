"""Proposal model representing a tutor's proposal for a student's request.

Attributes:
    id, requestId, tutorId
status: Pending, Accepted, Rejected, Withdrawn
createdAt, updatedAt
    """

class Proposal:
    def __init__(self, id, requestId, tutorId, status="Pending", createdAt=None, updatedAt=None):
        self.id = id
        self.requestId = requestId
        self.tutorId = tutorId
        self.status = status
        self.createdAt = createdAt
        self.updatedAt = updatedAt  

    def __post_init__(self):
        from datetime import datetime
        if self.createdAt is None:
            self.createdAt = datetime.now()
        if self.updatedAt is None:
            self.updatedAt = datetime.now()
        else:
            self.updatedAt = datetime.now()

    def to_dict(self):
        return {
            "id": self.id,
            "requestId": self.requestId,
            "tutorId": self.tutorId,
            "status": self.status,
            "createdAt": self.createdAt,
            "updatedAt": self.updatedAt
        }