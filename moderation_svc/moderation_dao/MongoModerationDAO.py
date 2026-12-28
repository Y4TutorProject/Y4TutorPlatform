import os
from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument

from moderation_svc.encryption import ContentCipher
from moderation_svc.models.HelpTicket import HelpTicket
from moderation_svc.models.Report import Report
from moderation_svc.models.Ticket import Ticket
from moderation_svc.objects.TicketStatus import ACTIVE_STATUSES


# Shown to someone until they acknowledge it.
NOTICE_TYPES = ["warn", "remove_tutor", "session_cancelled"]


class MongoModerationDAO:
    """MongoDB access for message reports, admin tickets, help tickets, and warnings and mutes."""

    def __init__(self, uri=None, db_name=None, key=None):
        self.client = MongoClient(
            uri or os.environ["MONGO_URI"],
            serverSelectionTimeoutMS=5000,
        )
        self.db = self.client[db_name or os.getenv("MONGO_DB_NAME", "moderation_db")]
        self.reports = self.db["reports"]
        self.tickets = self.db["tickets"]
        self.help_tickets = self.db["help_tickets"]
        self.sanctions = self.db["sanctions"]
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
        # For a reported user's history.
        self.tickets.create_index([("reportedUserId", ASCENDING), ("createdAt", DESCENDING)])
        self.help_tickets.create_index([("id", ASCENDING)], unique=True)
        # For a person's own help tickets and counting their recent ones.
        self.help_tickets.create_index([("requesterId", ASCENDING), ("createdAt", ASCENDING)])
        # For the admin queues.
        self.help_tickets.create_index([("level", ASCENDING), ("collegeId", ASCENDING)])
        self.help_tickets.create_index([("payment.sessionId", ASCENDING)], sparse=True)
        self.sanctions.create_index([("id", ASCENDING)], unique=True)
        # Looked up on every page and every message sent.
        self.sanctions.create_index([("userId", ASCENDING), ("type", ASCENDING)])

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

    def list_tickets(self, college_id=None, status=None):
        """Tickets newest first. college_id limits the list to one college; None lists every college."""
        query = {}
        if college_id is not None:
            query["collegeId"] = college_id
        if status is not None:
            query["status"] = status
        documents = self.tickets.find(query, {"_id": 0, "active": 0}).sort("updatedAt", DESCENDING)
        return [Ticket(document) for document in documents]

    def list_tickets_about(self, user_id, college_id=None):
        """Tickets about a reported user, newest first. college_id limits them to one college."""
        query = {"reportedUserId": user_id}
        if college_id is not None:
            query["collegeId"] = college_id
        documents = self.tickets.find(query, {"_id": 0, "active": 0}).sort("createdAt", DESCENDING)
        return [Ticket(document) for document in documents]

    def count_active_tickets_by_college(self):
        """{collegeId: {"open": n, "escalated": n}} for tickets still being worked on."""
        counts = {}
        for document in self.tickets.find({"active": True}, {"collegeId": 1, "level": 1}):
            college = counts.setdefault(document.get("collegeId"), {"open": 0, "escalated": 0})
            college["open"] += 1
            college["escalated"] += document["level"] == "platform" and document.get("collegeId") is not None
        # Complaints still with the tutor are not for admins yet.
        active = {"status": {"$in": [s.value for s in ACTIVE_STATUSES]}, "payment.stage": {"$ne": "tutor"}}
        for document in self.help_tickets.find(active, {"collegeId": 1, "escalatedAt": 1}):
            college = counts.setdefault(document["collegeId"], {"open": 0, "escalated": 0})
            college["open"] += 1
            college["escalated"] += document.get("escalatedAt") is not None
        return counts

    # Warnings and mutes

    def save_sanction(self, sanction) -> None:
        """Save a ticket's warning or mute. Saving it again replaces it, so a retry does not add another."""
        self.sanctions.replace_one({"id": sanction["id"]}, sanction, upsert=True)

    def list_unread_warnings(self, user_id):
        """Warnings, tutor removals and cancelled sessions this person has not acknowledged, newest first."""
        return list(self.sanctions.find({"userId": user_id, "type": {"$in": NOTICE_TYPES}, "acknowledgedAt": None}, {"_id": 0})
                    .sort("createdAt", DESCENDING))

    def get_active_mute(self, user_id, now):
        """The mute that ends last, or None if this person is not muted at the ISO timestamp `now`."""
        return self.sanctions.find_one({"userId": user_id, "type": "mute", "expiresAt": {"$gt": now}, "endedAt": None}, {"_id": 0},
                                       sort=[("expiresAt", DESCENDING)])

    def get_suspended_at(self, user_id):
        """When a ticket last suspended or banned this person, or None if it was undone."""
        ticket = self.tickets.find_one({"reportedUserId": user_id, "resolution.undoneAt": None, "$or": [
                                           {"resolution.suspendedUser": True}, {"resolution.action": "ban"}]},
                                       sort=[("resolution.at", DESCENDING)])
        return ticket["resolution"]["at"] if ticket else None

    def mark_undone(self, user_id, actions, now, admin) -> None:
        """Say on this person's tickets that these actions were undone, and stop showing them a notice."""
        done = [{"resolution.action": {"$in": actions}}]
        if "suspend" in actions:
            done.append({"resolution.suspendedUser": True})
        self.tickets.update_many({"reportedUserId": user_id, "resolution.undoneAt": None, "$or": done}, {"$set": {
            "resolution.undoneAt": now, "resolution.undoneByUsername": admin.get("username")}})
        self.sanctions.update_many({"userId": user_id, "type": {"$in": actions}, "acknowledgedAt": None},
                                   {"$set": {"acknowledgedAt": now}})

    def list_active_mutes(self, now, college_id=None, user_id=None):
        """(mute, ticket) pairs for mutes still running, the one that ends last first.

        A mute has its ticket's ID, and the ticket says which college it belongs
        to. college_id limits the list to one college; None lists every college.
        """
        query = {"type": "mute", "expiresAt": {"$gt": now}, "endedAt": None}
        if user_id is not None:
            query["userId"] = user_id
        mutes = list(self.sanctions.find(query, {"_id": 0}).sort("expiresAt", DESCENDING))
        tickets = {"id": {"$in": [mute["id"] for mute in mutes]}}
        if college_id is not None:
            tickets["collegeId"] = college_id
        found = {data["id"]: Ticket(data) for data in self.tickets.find(tickets, {"_id": 0, "active": 0})}
        return [(mute, found[mute["id"]]) for mute in mutes if mute["id"] in found]

    def set_reported_username(self, user_id, username) -> None:
        """Add a reported person's name to their tickets that were filed without one."""
        self.tickets.update_many({"reportedUserId": user_id, "reportedUsername": None},
                                 {"$set": {"reportedUsername": username}})

    def end_mutes(self, mute_ids, now, admin) -> None:
        """End these mutes now, and say so on their tickets."""
        self.sanctions.update_many({"id": {"$in": mute_ids}}, {"$set": {"endedAt": now, "endedById": admin["id"]}})
        self.tickets.update_many({"id": {"$in": mute_ids}}, {"$set": {
            "resolution.unmutedAt": now, "resolution.unmutedByUsername": admin.get("username")}})

    def acknowledge_warning(self, sanction_id, user_id, now):
        """Mark this person's warning as read. Returns whether they have that warning."""
        return self.sanctions.update_one({"id": sanction_id, "userId": user_id, "type": {"$in": NOTICE_TYPES}},
                                         {"$set": {"acknowledgedAt": now}}).matched_count == 1

    # Help tickets

    def add_help_ticket(self, ticket) -> None:
        self.help_tickets.insert_one(ticket.to_dict())

    def get_help_ticket(self, ticket_id):
        data = self.help_tickets.find_one({"id": ticket_id}, {"_id": 0})
        return HelpTicket(data) if data else None

    def list_help_tickets(self, query):
        """Matching help tickets, most recently updated first, without their messages or notes."""
        documents = self.help_tickets.find(query, {"_id": 0, "messages": 0, "notes": 0}).sort("updatedAt", DESCENDING)
        return [HelpTicket(document) for document in documents]

    def count_help_tickets_since(self, requester_id, since):
        """How many help tickets this person has opened since the ISO timestamp `since`."""
        return self.help_tickets.count_documents({"requesterId": requester_id, "createdAt": {"$gte": since}})

    def find_session_complaint(self, session_id):
        """The newest complaint ticket about a session."""
        data = self.help_tickets.find_one({"payment.sessionId": session_id, "payment.kind": "complaint"}, {"_id": 0},
                                          sort=[("createdAt", -1)])
        return HelpTicket(data) if data else None

    def update_help_ticket(self, ticket, changes, message=None, note=None):
        """Change a ticket that is still active and with the same admins as when it was loaded.

        Messages and notes are added rather than rewritten, so ones sent together are
        all kept. Returns None if the ticket was finished or escalated in the meantime.
        """
        update = {"$set": changes}
        added = {field: item for field, item in (("messages", message), ("notes", note)) if item}
        if added:
            update["$push"] = added
        data = self.help_tickets.find_one_and_update(
            {"id": ticket.id, "level": ticket.level.value, "status": {"$in": [s.value for s in ACTIVE_STATUSES]}},
            update, return_document=ReturnDocument.AFTER,
        )
        return HelpTicket(data) if data else None
