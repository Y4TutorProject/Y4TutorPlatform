import os

from pymongo import ASCENDING, MongoClient


class MongoReviewsDAO:
    """MongoDB access for review windows.

    A review window opens when a session is completed, so its student and tutor can each
    review the other until it closes. There is one window for each session.
    """

    def __init__(self, uri=None, db_name=None):
        self.client = MongoClient(uri or os.environ["MONGO_URI"], serverSelectionTimeoutMS=5000)
        self.db = self.client[db_name or os.getenv("MONGO_DB_NAME", "reviews_db")]
        self.windows = self.db["review_windows"]

    def connect_to_database(self):
        self.client.admin.command("ping")

    def setup_database(self):
        self.windows.create_index([("sessionId", ASCENDING)], unique=True)
        self.windows.create_index([("studentId", ASCENDING), ("closesAt", ASCENDING)])
        self.windows.create_index([("tutorId", ASCENDING), ("closesAt", ASCENDING)])

    def open_window(self, window):
        """Save a session's review window. sessions_svc may send the same event again, so a
        window that already exists is kept as it is. Returns True if this call opened it."""
        result = self.windows.update_one(
            {"sessionId": window["sessionId"]}, {"$setOnInsert": window}, upsert=True,
        )
        return result.upserted_id is not None

    def get_window(self, session_id):
        return self.windows.find_one({"sessionId": session_id}, {"_id": 0})
