import os

from pymongo import ASCENDING, MongoClient

from student_request_svc.models.Proposal import Proposal
from student_request_svc.models.timestamps import utc_now

# rejectedBySelectionId is internal bookkeeping and is never returned to callers.
PUBLIC_FIELDS = {"_id": 0, "rejectedBySelectionId": 0}


class MongoProposalsDAO:
    def __init__(self, uri=None, db_name=None, collection_name="proposals", client=None):
        # Transactions require the same client as the requests collection.
        self.client = client if client is not None else MongoClient(
            uri or os.environ["MONGO_URI"],
            serverSelectionTimeoutMS=5000,
        )
        self.db = self.client[db_name or os.getenv("MONGO_DB_NAME", "student_request_db")]
        self.collection = self.db[collection_name]

    def connect_to_database(self):
        if self.client is not None:
            self.client.admin.command("ping")
        return True

    def ensure_indexes(self):
        # A tutor can only send one proposal for each request.
        self.collection.create_index(
            [("requestId", ASCENDING), ("tutorId", ASCENDING)],
            unique=True,
        )
        # Ensure an index on the proposal ID for fast lookups
        self.collection.create_index(
            [("id", ASCENDING)],
            unique=True,
        )

    def create_proposal(self, proposal: Proposal, session=None):
        return self.collection.insert_one(proposal.to_dict(), session=session)

    def get_proposal_by_id(self, id):
        return self.collection.find_one({"id": id}, PUBLIC_FIELDS)

    def get_proposals_by_tutor_id(self, tutorId):
        return list(self.collection.find({"tutorId": tutorId}, PUBLIC_FIELDS))

    def find_proposal(self, id, session):
        return self.collection.find_one({"id": id}, {"_id": 0}, session=session)

    def transition_proposals(self, query, update, session):
        """Transition multiple proposals based on the given query and update.

        Args:
            query (dict): The query to match proposals.
            update (dict): The update to apply to matched proposals.
            session: The MongoDB session for the transaction.

        Returns:
            pymongo.results.UpdateResult: The result of the update operation.
        """
        update = {**update, "$set": {**update.get("$set", {}), "updatedAt": utc_now()}}
        return self.collection.update_many(query, update, session=session)

    def withdraw_proposal(self, id, tutor_id):
        result = self.collection.update_one(
            {"id": id, "tutorId": tutor_id, "status": {"$nin": ["Accepted", "Rejected"]}},
            {"$set": {"status": "Withdrawn", "updatedAt": utc_now()}},
        )
        return result.matched_count == 1

    def update_proposal(self, id, update_fields):
        return self.collection.update_one(
            {"id": id}, {"$set": {**update_fields, "updatedAt": utc_now()}}
        )

    def delete_proposal(self, id):
        return self.collection.delete_one({"id": id})

    def delete_proposals_by_request_id(self, requestId):
        return self.collection.delete_many({"requestId": requestId})
    
    def get_proposals_by_request_id(self, requestId):
        return list(self.collection.find({"requestId": requestId}, PUBLIC_FIELDS))