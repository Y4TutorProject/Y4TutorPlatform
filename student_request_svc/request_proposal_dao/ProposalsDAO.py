import os

from pymongo import ASCENDING, MongoClient

from models.Proposal import Proposal


class MongoProposalsDAO:
    def __init__(self, uri=None, db_name=None, collection_name="proposals"):
        self.client = MongoClient(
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

    def create_proposal(self, proposal: Proposal):
        return self.collection.insert_one(proposal.to_dict())

    def get_proposal_by_id(self, id):
        return self.collection.find_one({"id": id}, {"_id": 0})

    def get_proposals_by_tutor_id(self, tutorId):
        return list(self.collection.find({"tutorId": tutorId}, {"_id": 0}))

    def update_proposal(self, id, update_fields):
        return self.collection.update_one({"id": id}, {"$set": update_fields})

    def delete_proposal(self, id):
        return self.collection.delete_one({"id": id})

    def delete_proposals_by_request_id(self, requestId):
        return self.collection.delete_many({"requestId": requestId})
    
    def get_proposals_by_request_id(self, requestId):
        return list(self.collection.find({"requestId": requestId}, {"_id": 0}))