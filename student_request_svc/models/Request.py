"""Request model representing a student's request for a tutor.

Attributes:
    id (str): Unique identifier for the request.
    studentId (str): Identifier for the student making the request.
    moduleId (str): Identifier for the module related to the request.
    collegeId (str): Identifier for the college related to the request.
    description (str): Description of the tutoring request.
    requestType (str): How the request came about (direct, proposal).
    preferredTime (str): Preferred time for the tutoring session.
    location (str): Location for the tutoring session.
    budget (float, optional): Budget for the tutoring session.
    status (str): Status of the request (Open, Accepted, Pending_Confirmation, Cancelled).
    acceptedProposalId (str, optional): Identifier for the accepted proposal.
    sessionId (str, optional): Identifier for the tutoring session.
    createdAt (str, optional): ISO 8601 UTC time the request was created.
    updatedAt (str, optional): ISO 8601 UTC time the request was last updated.
"""
from models.timestamps import utc_now


class TutoringRequest:
    def __init__(self, id, studentId, moduleId,collegeId, description, preferredTime, location, budget=None, status="Open", acceptedProposalId=None, sessionId=None, createdAt=None, updatedAt=None, requestType="proposal"):
        self.id = id
        self.studentId = studentId
        self.moduleId = moduleId
        self.collegeId = collegeId
        self.description = description
        self.requestType = requestType
        self.preferredTime = preferredTime
        self.location = location
        self.budget = budget
        self.status = status
        self.acceptedProposalId = acceptedProposalId
        self.sessionId = sessionId
        self.createdAt = createdAt or utc_now()
        self.updatedAt = updatedAt or self.createdAt

    def to_dict(self):
        return {
            "id": self.id,
            "studentId": self.studentId,
            "moduleId": self.moduleId,
            "collegeId": self.collegeId,
            "description": self.description,
            "requestType": self.requestType,
            "preferredTime": self.preferredTime,
            "location": self.location,
            "budget": self.budget,
            "status": self.status,
            "acceptedProposalId": self.acceptedProposalId,
            "sessionId": self.sessionId,
            "createdAt": self.createdAt,
            "updatedAt": self.updatedAt
        }