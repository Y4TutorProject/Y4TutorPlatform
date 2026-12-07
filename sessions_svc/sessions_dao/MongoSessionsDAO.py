import os
from pymongo import ASCENDING, MongoClient

from sessions_svc.models.Session import Session


class MongoSessionsDAO:
    """MongoDB access for tutoring sessions."""

    def __init__(self, uri=None, db_name=None, collection_name=None):
        self.client = MongoClient(
            uri or os.environ["MONGO_URI"],
            serverSelectionTimeoutMS=5000,
        )
        self.db = self.client[
            db_name or os.getenv("MONGO_DB_NAME", "sessions_db")
        ]
        self.sessions = self.db[
            collection_name or os.getenv("MONGO_COLLECTION_NAME", "sessions")
        ]

    def connect_to_database(self):
        self.client.admin.command("ping")
        return True

    def setup_database(self):
        self.sessions.create_index([("id", ASCENDING)], unique=True)
        # For cancelling someone's upcoming sessions.
        self.sessions.create_index([("tutorId", ASCENDING), ("status", ASCENDING)])
        self.sessions.create_index([("studentId", ASCENDING), ("status", ASCENDING)])
        self.sessions.create_index([("cancelledForTicket", ASCENDING)], sparse=True)

    def add_session(self, session) -> None:
        """Add a new session to the database."""
        self.sessions.insert_one(session.to_dict())

    def get_session(self, session_id):
        """Retrieve a session by its ID, or None if it doesn't exist."""
        data = self.sessions.find_one({"id": session_id})
        return Session(data) if data else None

    def list_booked(self, user_id, tutor_only=False):
        """Booked sessions this person is part of, or only the ones they teach."""
        people = [{"tutorId": user_id}] if tutor_only else [{"tutorId": user_id}, {"studentId": user_id}]
        return [Session(data) for data in self.sessions.find({"status": "booked", "$or": people})]

    def cancel_for_ticket(self, session_id, ticket_id):
        """Cancel a session because of a moderation ticket. Returns whether it was still booked."""
        return self.sessions.update_one(
            {"id": session_id, "status": "booked"},
            {"$set": {"status": "cancelled", "cancelledForTicket": ticket_id}},
        ).modified_count == 1

    def list_cancelled_for(self, ticket_id):
        """Every session cancelled because of this ticket."""
        return [Session(data) for data in self.sessions.find({"cancelledForTicket": ticket_id})]

    def update_session(self, session) -> None:
        """Update an existing session in the database."""
        self.sessions.update_one(
            {"id": session.id}, {"$set": session.to_dict()}
        )
