import os
from pymongo import ASCENDING, MongoClient

class MongoPaymentsDAO:
    """MongoDB access for payments and handled provider events."""

    def __init__(self, uri=None, db_name=None):
        self.client = MongoClient(uri or os.environ["MONGO_URI"],
                                  serverSelectionTimeoutMS=5000)
        self.db = self.client[db_name or os.getenv("MONGO_DB_NAME", "payments_db")]
        self.payments = self.db["payments"]
        self.provider_events = self.db["provider_events"]

    def connect_to_database(self):
        self.client.admin.command('ping')

    def setup_database(self):
        self.payments.create_index([("sessionId", ASCENDING)], unique=True)
        self.provider_events.create_index([("provider", ASCENDING), ("id", ASCENDING)], unique=True)

    def record_sessions(self, session, status):
        """Create the session's payment record if needed, then save its status"""
        details = {
            "tutorId": session["tutorId"],
            "studentId": session["studentId"],
            "amount": session["price"],
        }
        if status == "booked":
            # Only for a new record, so a repeated booking can't undo a cancellation.
            change = {"$setOnInsert": {**details, "sessionStatus": status}}
        else:
            change = {"$setOnInsert": details, "$set": {"sessionStatus": status}}
        self.payments.update_one({"sessionId": session["id"]}, change, upsert=True)

    def event_handled(self, provider, event_id):
        return self.provider_events.find_one({"provider": provider, "id": event_id}) is not None

    def mark_event_handled(self, provider, event_id, event_type):
        self.provider_events.update_one(
            {"provider": provider, "id": event_id},
            {"$set": {"type": event_type}},
            upsert=True,
        )
