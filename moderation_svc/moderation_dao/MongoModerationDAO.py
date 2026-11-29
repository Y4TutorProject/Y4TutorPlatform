import os
from pymongo import ASCENDING, DESCENDING, MongoClient

from moderation_svc.encryption import ContentCipher
from moderation_svc.models.Report import Report


class MongoModerationDAO:
    """MongoDB access for message reports and admin tickets."""

    def __init__(self, uri=None, db_name=None, key=None):
        self.client = MongoClient(
            uri or os.environ["MONGO_URI"],
            serverSelectionTimeoutMS=5000,
        )
        self.db = self.client[db_name or os.getenv("MONGO_DB_NAME", "moderation_db")]
        self.reports = self.db["reports"]
        self.tickets = self.db["tickets"]
        # The copy of the reported message is encrypted at rest with its own key.
        self.cipher = ContentCipher(key or os.environ.get("MODERATION_KEY"))

    def connect_to_database(self):
        self.client.admin.command("ping")
        return True

    def setup_database(self):
        self.reports.create_index([("id", ASCENDING)], unique=True)
        self.tickets.create_index([("id", ASCENDING)], unique=True)

    def add_report(self, report) -> None:
        """Add a new report to the database."""
        document = report.to_dict()
        if document["content"] is not None:
            document["content"] = self.cipher.encrypt(document["content"])
        self.reports.insert_one(document)

    def get_report(self, report_id):
        """Retrieve a report by its ID, or None if it doesn't exist."""
        data = self.reports.find_one({"id": report_id}, {"_id": 0})
        if data is None:
            return None
        if data.get("content") is not None:
            data["content"] = self.cipher.decrypt(data["content"])
        return Report(data)

    def list_reports(self, college_id=None, status=None):
        """List reports newest first, without the message copy.

        college_id limits the list to one college; None lists every college.
        """
        query = {}
        if college_id is not None:
            query["collegeId"] = college_id
        if status is not None:
            query["status"] = status
        documents = self.reports.find(query, {"_id": 0, "content": 0}).sort("createdAt", DESCENDING)
        return [Report(document) for document in documents]
