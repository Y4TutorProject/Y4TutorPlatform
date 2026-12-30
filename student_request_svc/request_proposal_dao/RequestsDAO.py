import os

from student_request_svc.models.timestamps import utc_now

class MongoRequestsDAO:
    def __init__(self,uri=None, db_name=None, collection_name="requests"):
        from pymongo import MongoClient
        self.client = MongoClient(
            uri or os.environ["MONGO_URI"],
            serverSelectionTimeoutMS=5000,
        )
        self.db = self.client[db_name or os.getenv("MONGO_DB_NAME", "student_request_db")]
        self.collection = self.db[collection_name]

    def connect_to_database(self):
        if self.collection.database.client is not None:
            self.collection.database.client.admin.command("ping")
        return True

    def ensure_indexes(self):

        self.collection.create_index(
            [("id", 1)],
            unique=True,
        )
        self.collection.database["request_auth_nonces"].create_index(
            "expiresAt", expireAfterSeconds=0
        )

    def register_auth_nonce(self, nonce, expires_at):
        self.collection.database["request_auth_nonces"].insert_one(
            {"_id": nonce, "expiresAt": expires_at}
        )

    def run_transaction(self, callback):
        """Run callback(session) atomically, retrying transient failures."""
        from pymongo import ReadPreference
        from pymongo.read_concern import ReadConcern
        from pymongo.write_concern import WriteConcern

        with self.client.start_session() as session:
            return session.with_transaction(
                callback,
                read_concern=ReadConcern("snapshot"),
                write_concern=WriteConcern("majority"),
                read_preference=ReadPreference.PRIMARY,
            )

    def find_request(self, request_id, session):
        return self.collection.find_one({"id": request_id}, {"_id": 0}, session=session)

    def transition_request(self, query, update_fields, session):
        result = self.collection.update_one(
            query, {"$set": {**update_fields, "updatedAt": utc_now()}}, session=session
        )
        return result.matched_count == 1

    def create_request(self, request):
        return self.collection.insert_one(request.to_dict())

    def get_request_by_id(self, id):
        return self.collection.find_one({"id": id}, {"_id": 0})

    def update_request(self, id, update_fields):
        return self.collection.update_one(
            {"id": id}, {"$set": {**update_fields, "updatedAt": utc_now()}}
        )

    def delete_request(self, id):
        return self.collection.delete_one({"id": id})

    def delete_owned_request(self, request_id, student_id, college_id):
        return self.collection.delete_one({
            "id": request_id,
            "studentId": student_id,
            "collegeId": college_id,
            "status": {"$nin": ["Accepted", "Cancelled"]},
        })

    def get_requests_by_student_id(self, studentId):
        return list(self.collection.find({"studentId": studentId}, {"_id": 0}))

    def get_authorized_requests(self, student_id, college_id, modules=None):
        query = {"studentId": student_id, "collegeId": college_id}
        if modules is not None:
            query["moduleId"] = {"$in": modules}
        return list(self.collection.find(query, {"_id": 0}))

    def update_owned_request(self, request_id, student_id, college_id, update_fields):
        from pymongo import ReturnDocument
        return self.collection.find_one_and_update(
            {
                "id": request_id, "studentId": student_id, "collegeId": college_id,
                "status": {"$nin": ["Accepted", "Cancelled"]},
            },
            {"$set": {**update_fields, "updatedAt": utc_now()}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )

    def get_requests_by_module_id(self,collegeId, moduleId):
        return list(self.collection.find({"collegeId": collegeId, "moduleId": moduleId}, {"_id": 0}))

    def get_requests_by_status(self, status):
        return list(self.collection.find({"status": status}, {"_id": 0}))

    def get_requests_by_request_id(self, requestId):
        return list(self.collection.find({"id": requestId}, {"_id": 0}))
    