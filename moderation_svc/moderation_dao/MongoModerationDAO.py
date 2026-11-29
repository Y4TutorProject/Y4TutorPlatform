import os
from pymongo import ASCENDING, MongoClient

from moderation_svc.models.Report import Report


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

    def add_report(self, report) -> None:
        """Add a new report to the database."""
        self.reports.insert_one(report.to_dict())

    def get_report(self, report_id):
        """Retrieve a report by its ID, or None if it doesn't exist."""
        data = self.reports.find_one({"id": report_id})
        return Report(data) if data else None
