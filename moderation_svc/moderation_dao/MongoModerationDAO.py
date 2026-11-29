import os
from pymongo import ASCENDING, DESCENDING, MongoClient

from moderation_svc.encryption import ContentCipher
from moderation_svc.models.Report import Report
from moderation_svc.models.Ticket import Ticket
from moderation_svc.objects.TicketStatus import ACTIVE_STATUSES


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
        # One active ticket per reported message or review; new reports join it.
        self.tickets.create_index(
            [("source", ASCENDING), ("targetId", ASCENDING)],
            unique=True, partialFilterExpression={"active": True}, name="one_active_ticket_per_target",
        )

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

    def close_reports(self, report_ids):
        """Mark these reports closed, so their reporters can report again."""
        self.reports.update_many({"id": {"$in": list(report_ids)}}, {"$set": {"status": "closed"}})

    def list_reports_by_ids(self, report_ids):
        """The reports on a ticket, oldest first, with their decrypted message copies."""
        reports = []
        for data in self.reports.find({"id": {"$in": list(report_ids)}}, {"_id": 0}).sort("createdAt", ASCENDING):
            if data.get("content") is not None:
                data["content"] = self.cipher.decrypt(data["content"])
            reports.append(Report(data))
        return reports

    # Tickets

    @staticmethod
    def _ticket_document(ticket):
        document = ticket.to_dict()
        del document["reportCount"]  # worked out from reportIds
        # Stored so the unique index only covers tickets still being worked on.
        document["active"] = ticket.status in ACTIVE_STATUSES
        return document

    def add_ticket(self, ticket) -> None:
        """Add a new ticket. Raises DuplicateKeyError if the target already has an active ticket."""
        self.tickets.insert_one(self._ticket_document(ticket))

    def update_ticket(self, ticket) -> None:
        self.tickets.update_one({"id": ticket.id}, {"$set": self._ticket_document(ticket)})

    def get_ticket(self, ticket_id):
        data = self.tickets.find_one({"id": ticket_id}, {"_id": 0, "active": 0})
        return Ticket(data) if data else None

    def get_active_ticket(self, source, target_id):
        """The open or in-progress ticket for this message or review, if there is one."""
        data = self.tickets.find_one({"source": source, "targetId": target_id, "active": True}, {"_id": 0, "active": 0})
        return Ticket(data) if data else None

    def add_report_to_ticket(self, ticket_id, report_id, reason, updated_at) -> None:
        """Join a report to a ticket without overwriting changes made at the same time."""
        self.tickets.update_one({"id": ticket_id}, {
            "$addToSet": {"reportIds": report_id, "reasons": reason},
            "$set": {"updatedAt": updated_at},
        })

    def list_tickets(self, college_id=None, level=None, status=None):
        """Tickets newest first. college_id and level narrow the list; None means any."""
        query = {}
        if college_id is not None:
            query["collegeId"] = college_id
        if level is not None:
            query["level"] = level
        if status is not None:
            query["status"] = status
        documents = self.tickets.find(query, {"_id": 0, "active": 0}).sort("updatedAt", DESCENDING)
        return [Ticket(document) for document in documents]

    def count_active_tickets_by_college(self):
        """{collegeId: {"open": n, "escalated": n}} for tickets still being worked on."""
        counts = {}
        for document in self.tickets.find({"active": True}, {"collegeId": 1, "level": 1}):
            college = counts.setdefault(document.get("collegeId"), {"open": 0, "escalated": 0})
            college["open"] += 1
            college["escalated"] += document["level"] == "platform" and document.get("collegeId") is not None
        return counts
