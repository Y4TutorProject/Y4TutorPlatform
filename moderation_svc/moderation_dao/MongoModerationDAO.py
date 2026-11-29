import os
from pymongo import ASCENDING, MongoClient


class MongoModerationDAO:
    """MongoDB access for message reports and admin tickets."""

    def __init__(self, uri=None, db_name=None):
        self.client = MongoClient(
            uri or os.environ["MONGO_URI"],
            serverSelectionTimeoutMS=5000,
        )
        self.db = self.client[db_name or os.getenv("MONGO_DB_NAME", "moderation_db")]
        self.reports = self.db["reports"]
        self.tickets = self.db["tickets"]

    def connect_to_database(self):
        self.client.admin.command("ping")
        return True

    def setup_database(self):
        self.reports.create_index([("id", ASCENDING)], unique=True)
        self.tickets.create_index([("id", ASCENDING)], unique=True)
