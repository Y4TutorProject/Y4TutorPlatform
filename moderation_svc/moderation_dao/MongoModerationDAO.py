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
        # One open report per person per message or review. Backs up the check in the app
        # when two reports arrive at once.
        self.reports.create_index(
            [("reporterId", ASCENDING), ("source", ASCENDING), ("targetId", ASCENDING)],
            unique=True, partialFilterExpression={"status": "open"}, name="one_open_report_per_target",
        )
        # For counting a person's recent reports.
        self.reports.create_index([("reporterId", ASCENDING), ("createdAt", ASCENDING)])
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

    def has_open_report(self, reporter_id, source, target_id):
        """Whether this person already has an open report about this message or review."""
        return self.reports.count_documents(
            {"reporterId": reporter_id, "source": source, "targetId": target_id, "status": "open"}, limit=1,
        ) > 0

    def count_reports_since(self, reporter_id, since):
        """How many reports this person has filed since the ISO timestamp `since`."""
        return self.reports.count_documents({"reporterId": reporter_id, "createdAt": {"$gte": since}})
