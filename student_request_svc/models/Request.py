"""Request model representing a student's request for a tutor.

Attributes:
    id (str): Unique identifier for the request.
    studentId (str): Identifier for the student making the request.
    moduleId (str): Identifier for the module related to the request.
    collegeId (str): Identifier for the college related to the request.
    description (str): Description of the tutoring request.
    preferredTime (str): Preferred time for the tutoring session.
    location (str): Location for the tutoring session.
    budget (float, optional): Budget for the tutoring session.
    status (str): Status of the request (Open, Accepted, Cancelled).
    acceptedProposalId (str, optional): Identifier for the accepted proposal.
    sessionId (str, optional): Identifier for the tutoring session.
    createdAt (datetime, optional): Timestamp when the request was created.
    updatedAt (datetime, optional): Timestamp when the request was last updated.
"""
from datetime import datetime
class TutoringRequest:
    def __init__(self, id, studentId, moduleId,collegeId, description, preferredTime, location, budget=None, status="Open", acceptedProposalId=None, sessionId=None, createdAt=None, updatedAt=None):
        self.id = id
        self.studentId = studentId
        self.moduleId = moduleId
        self.collegeId = collegeId
        self.description = description
        self.preferredTime = preferredTime
        self.location = location
        self.budget = budget
        self.status = status
        self.acceptedProposalId = acceptedProposalId
        self.sessionId = sessionId
        self.createdAt = createdAt
        self.updatedAt = updatedAt

    def __post_init__(self):
        if self.createdAt is None:
            self.createdAt = datetime.now()
        if self.updatedAt is None:
            self.updatedAt = datetime.now()
        else:
            self.updatedAt = datetime.now()
        # convert datetime objects to ISO format for consistency
        if isinstance(self.createdAt, datetime):
            self.createdAt = self.createdAt.isoformat()
        if isinstance(self.updatedAt, datetime):
            self.updatedAt = self.updatedAt.isoformat()

    def to_dict(self):
        return {
            "id": self.id,
            "studentId": self.studentId,
            "moduleId": self.moduleId,
            "collegeId": self.collegeId,
            "description": self.description,
            "preferredTime": self.preferredTime,
            "location": self.location,
            "budget": self.budget,
            "status": self.status,
            "acceptedProposalId": self.acceptedProposalId,
            "sessionId": self.sessionId,
            "createdAt": self.createdAt,
            "updatedAt": self.updatedAt
        }