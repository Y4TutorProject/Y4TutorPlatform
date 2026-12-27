import os
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

from sessions_svc.models.Session import Session


class MongoSessionsDAO:
    """MongoDB access for session proposals and tutoring sessions.

    A session has the same ID as the proposal it came from. Events waiting to be
    sent are kept in its `events` list, so they are saved with the change itself.
    """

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
        self.proposals = self.db["proposals"]

    def connect_to_database(self):
        self.client.admin.command("ping")
        return True

    def setup_database(self):
        self.sessions.create_index([("id", ASCENDING)], unique=True)
        # For cancelling someone's upcoming sessions.
        self.sessions.create_index([("tutorId", ASCENDING), ("status", ASCENDING)])
        self.sessions.create_index([("studentId", ASCENDING), ("status", ASCENDING)])
        self.sessions.create_index([("cancelledForTicket", ASCENDING)], sparse=True)
        # For the worker.
        self.sessions.create_index([("status", ASCENDING), ("endTime", ASCENDING)])
        self.sessions.create_index([("events.target", ASCENDING)], sparse=True)
        self.proposals.create_index([("id", ASCENDING)], unique=True)
        self.proposals.create_index([("tutorId", ASCENDING), ("startTime", DESCENDING)])
        self.proposals.create_index([("studentId", ASCENDING), ("startTime", DESCENDING)])

    def add_proposal(self, proposal) -> None:
        self.proposals.insert_one(dict(proposal))

    def get_proposal(self, proposal_id):
        return self.proposals.find_one({"id": proposal_id}, {"_id": 0})

    def move_proposal(self, proposal_id, new_status, allowed, **details):
        """Change a proposal's status if it is one of `allowed`. Returns whether it was."""
        return self.proposals.update_one(
            {"id": proposal_id, "status": {"$in": list(allowed)}}, {"$set": {"status": new_status, **details}},
        ).matched_count == 1

    def list_proposals(self, user_id):
        """Every proposal this person made or received, latest session first."""
        return list(self.proposals.find(
            {"$or": [{"tutorId": user_id}, {"studentId": user_id}]}, {"_id": 0},
        ).sort("startTime", DESCENDING))

    def add_session(self, session, events=()) -> bool:
        """Add a new session and the events to send. Returns False if it already exists."""
        try:
            self.sessions.insert_one({**session.to_dict(), "events": list(events)})
        except DuplicateKeyError:
            return False
        return True

    def get_sessions(self, session_ids):
        """The sessions with these IDs, by ID."""
        return {data["id"]: Session(data) for data in self.sessions.find({"id": {"$in": list(session_ids)}})}

    def get_session(self, session_id):
        """Retrieve a session by its ID, or None if it doesn't exist."""
        data = self.sessions.find_one({"id": session_id})
        return Session(data) if data else None

    def list_booked(self, user_id, tutor_only=False):
        """Booked sessions this person is part of, or only the ones they teach."""
        people = [{"tutorId": user_id}] if tutor_only else [{"tutorId": user_id}, {"studentId": user_id}]
        return [Session(data) for data in self.sessions.find({"status": "booked", "$or": people})]

    def finish_session(self, session_id, new_status, events=(), **details):
        """Complete or cancel a session and save the events to send. Returns whether it was still booked."""
        return self.sessions.update_one(
            {"id": session_id, "status": "booked"},
            {"$set": {"status": new_status.value, **details}, "$push": {"events": {"$each": list(events)}}},
        ).modified_count == 1

    def list_ended(self, now):
        """IDs of booked sessions that have ended. Times are UTC strings in one format, so they compare in order.

        A held session is not completed, so its tutor is not paid until the student chooses what happens.
        """
        return [data["id"] for data in self.sessions.find(
            {"status": "booked", "endTime": {"$lte": now}, "hold": None}, {"id": 1})]

    # Holding a student's sessions while their account is under review (YGPT-147).

    def hold_upcoming(self, student_id, ticket_id, now):
        """Hold the student's sessions that have not started. Safe to repeat."""
        query = {"studentId": student_id, "status": "booked", "startTime": {"$gt": now}, "hold": None}
        for data in self.sessions.find(query, {"id": 1}):  # one by one, so each gets its own hold
            self.sessions.update_one({**query, "id": data["id"]}, {"$set": {
                "hold": {"ticketId": ticket_id, "since": now, "status": "held", "pendingChangeAt": None},
                "reschedule": None}})

    def list_held(self, student_id):
        return [Session(data) for data in self.sessions.find({"studentId": student_id, "status": "booked",
                                                              "hold": {"$ne": None}})]

    def mark_pending_change(self, soon, now):
        """Tell tutors not to attend held sessions starting before `soon`. Returns the sessions marked."""
        query = {"status": "booked", "hold.status": "held", "hold.pendingChangeAt": None, "startTime": {"$lte": soon}}
        found = [Session(data) for data in self.sessions.find(query)]
        if found:
            self.sessions.update_many({**query, "id": {"$in": [s.id for s in found]}},
                                      {"$set": {"hold.pendingChangeAt": now}})
        return found

    def release_holds(self, student_id, now):
        """The student was let back in, so they choose what happens to each held session."""
        self.sessions.update_many({"studentId": student_id, "status": "booked", "hold.status": "held"},
                                  {"$set": {"hold.status": "choose", "hold.releasedAt": now}})

    def clear_hold(self, session_id, **changes):
        """The student goes ahead with a held session. Returns whether it was waiting for them."""
        return self.sessions.update_one({"id": session_id, "status": "booked", "hold.status": "choose"},
                                        {"$set": {"hold": None, **changes}}).modified_count == 1

    # Rescheduling, for any booked session.

    def propose_time(self, session_id, proposal):
        """Save a new time one person asked for, replacing any earlier one. Returns whether it was saved."""
        return self.sessions.update_one({"id": session_id, "status": "booked", "hold.status": {"$ne": "held"}},
                                        {"$set": {"reschedule": proposal}}).modified_count == 1

    def change_proposal(self, session_id, proposal, changes, events=()):
        """Change a booked session if the proposal is still the one waiting. Returns whether it was.

        Moving the session also ends a hold, as the student has chosen what happens.
        """
        return self.sessions.update_one(
            {"id": session_id, "status": "booked", "reschedule.at": proposal["at"]},
            {"$set": changes, "$push": {"events": {"$each": list(events)}}}).modified_count == 1

    def list_unanswered_cancellations(self, now):
        """Booked sessions that have started while a reschedule asked for instead of cancelling was waiting."""
        return [Session(data) for data in self.sessions.find(
            {"status": "booked", "reschedule.insteadOfCancelling": True, "startTime": {"$lte": now}})]

    def list_with_events(self):
        """Sessions with events still to send."""
        return list(self.sessions.find({"events.target": {"$exists": True}}))

    def remove_event(self, session_id, entry) -> None:
        self.sessions.update_one({"id": session_id}, {"$pull": {"events": entry}})

    def list_cancelled_for(self, ticket_id):
        """Every session cancelled because of this ticket."""
        return [Session(data) for data in self.sessions.find({"cancelledForTicket": ticket_id})]
