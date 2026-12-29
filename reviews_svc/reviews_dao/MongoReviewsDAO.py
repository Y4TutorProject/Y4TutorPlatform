import os
from datetime import timedelta

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError


class DuplicateReview(Exception):
    """This person has already reviewed this session."""


class MongoReviewsDAO:
    """MongoDB access for review windows and reviews.

    A review window opens when a session is completed, so its student and tutor can each
    review the other until it closes. There is one window for each session, and at most one
    review from each person in it.
    """

    def __init__(self, uri=None, db_name=None):
        self.client = MongoClient(uri or os.environ["MONGO_URI"], serverSelectionTimeoutMS=5000)
        self.db = self.client[db_name or os.getenv("MONGO_DB_NAME", "reviews_db")]
        self.windows = self.db["review_windows"]
        self.reviews = self.db["reviews"]
        self.alerts = self.db["review_alerts"]
        self.notifications = self.db["notifications"]

    def connect_to_database(self):
        self.client.admin.command("ping")

    def setup_database(self):
        self.windows.create_index([("sessionId", ASCENDING)], unique=True)
        self.windows.create_index([("studentId", ASCENDING), ("closesAt", ASCENDING)])
        self.windows.create_index([("tutorId", ASCENDING), ("closesAt", ASCENDING)])
        self.reviews.create_index([("sessionId", ASCENDING), ("reviewerId", ASCENDING)], unique=True)
        self.reviews.create_index([("revieweeId", ASCENDING), ("direction", ASCENDING), ("createdAt", DESCENDING)])
        self.reviews.create_index([("id", ASCENDING)], unique=True, sparse=True)
        self.reviews.create_index([("reviewerId", ASCENDING), ("createdAt", DESCENDING)])
        self.alerts.create_index([("userId", ASCENDING), ("kind", ASCENDING), ("raisedAt", DESCENDING)])
        self.alerts.create_index([("sent", ASCENDING)])
        self.notifications.create_index([("key", ASCENDING)], unique=True)
        self.notifications.create_index([("status", ASCENDING), ("createdAt", ASCENDING)])
        self.notifications.create_index([("deleteAt", ASCENDING)], expireAfterSeconds=0)

    def open_window(self, window):
        """Save a session's review window. sessions_svc may send the same event again, so a
        window that already exists is kept as it is. Returns True if this call opened it."""
        result = self.windows.update_one(
            {"sessionId": window["sessionId"]}, {"$setOnInsert": window}, upsert=True,
        )
        return result.upserted_id is not None

    def get_window(self, session_id):
        return self.windows.find_one({"sessionId": session_id}, {"_id": 0})

    def open_windows_for(self, user_id, now):
        """Windows still open where this person took part and has not left a review yet."""
        windows = list(self.windows.find(
            {"$or": [{"studentId": user_id}, {"tutorId": user_id}], "closesAt": {"$gt": now}},
            {"_id": 0},
        ).sort("closesAt", ASCENDING))
        reviewed = {review["sessionId"] for review in self.reviews.find(
            {"reviewerId": user_id, "sessionId": {"$in": [w["sessionId"] for w in windows]}},
            {"sessionId": 1},
        )}
        return [window for window in windows if window["sessionId"] not in reviewed]

    def add_review(self, review):
        """Save a review. Raises DuplicateReview if this person already reviewed the session."""
        try:
            self.reviews.insert_one(dict(review))
        except DuplicateKeyError as error:
            raise DuplicateReview() from error

    def reviews_about(self, user_id, direction, limit):
        return list(self.reviews.find(
            {"revieweeId": user_id, "direction": direction, "hidden": None}, {"_id": 0},
        ).sort("createdAt", DESCENDING).limit(limit))

    def rating_summary(self, user_id, direction):
        """How many reviews someone has in one direction, and their average to one decimal place."""
        result = list(self.reviews.aggregate([
            {"$match": {"revieweeId": user_id, "direction": direction, "hidden": None}},
            {"$group": {"_id": None, "count": {"$sum": 1}, "average": {"$avg": "$rating"}}},
        ]))
        if not result or not result[0]["count"]:
            return {"count": 0, "average": None}
        return {"count": result[0]["count"], "average": round(result[0]["average"], 1)}

    def rating_summaries(self, user_ids, direction):
        """rating_summary for several people at once, as {id: summary}. Nobody is left out."""
        found = {row["_id"]: row for row in self.reviews.aggregate([
            {"$match": {"revieweeId": {"$in": list(user_ids)}, "direction": direction, "hidden": None}},
            {"$group": {"_id": "$revieweeId", "count": {"$sum": 1}, "average": {"$avg": "$rating"}}},
        ])}
        return {user_id: ({"count": found[user_id]["count"], "average": round(found[user_id]["average"], 1)}
                          if user_id in found and found[user_id]["count"] else {"count": 0, "average": None})
                for user_id in user_ids}

    def get_review(self, review_id):
        return self.reviews.find_one({"id": review_id}, {"_id": 0})

    def hide_review(self, review_id, hidden):
        """Hide a review, keeping the first time it was hidden."""
        self.reviews.update_one({"id": review_id, "hidden": None}, {"$set": {"hidden": hidden}})

    def low_reviews(self, field, user_id, max_rating, since):
        """Shown reviews of max_rating stars or fewer since `since`, where `field` is this person:
        revieweeId for reviews about them, reviewerId for reviews they wrote. Newest first."""
        return list(self.reviews.find(
            {field: user_id, "rating": {"$lte": max_rating}, "createdAt": {"$gte": since}, "hidden": None},
            {"_id": 0},
        ).sort("createdAt", DESCENDING))

    def alert_raised_since(self, user_id, kind, since):
        return self.alerts.count_documents({"userId": user_id, "kind": kind, "raisedAt": {"$gte": since}}, limit=1) > 0

    def add_alert(self, alert):
        self.alerts.insert_one(dict(alert))

    def unsent_alerts(self):
        return list(self.alerts.find({"sent": False}, {"_id": 0}).sort("raisedAt", ASCENDING))

    def mark_alert_sent(self, alert_id):
        self.alerts.update_one({"id": alert_id}, {"$set": {"sent": True}})

    # Notifications for notification_svc. The key stops one being saved twice. One not sent
    # within NOTIFICATION_EXPIRY is dropped, and sent ones are deleted after NOTIFICATION_KEEP.

    NOTIFICATION_EXPIRY = timedelta(hours=24)
    NOTIFICATION_KEEP = timedelta(days=30)

    def queue_notification(self, key, kind, recipient_id, role, payload, now):
        self.notifications.update_one({"key": key}, {"$setOnInsert": {
            "kind": kind, "recipientId": recipient_id, "role": role, "payload": payload, "status": "pending", "attempts": 0,
            "createdAt": now.replace(microsecond=0).isoformat(), "deleteAt": now + self.NOTIFICATION_KEEP}},
            upsert=True)

    def list_pending_notifications(self, now, limit=20):
        """The oldest pending notifications. Ones too old to send are dropped first."""
        too_old = (now - self.NOTIFICATION_EXPIRY).replace(microsecond=0).isoformat()
        self.notifications.update_many({"status": "pending", "createdAt": {"$lt": too_old}},
                                       {"$set": {"status": "expired"}})
        return list(self.notifications.find({"status": "pending"}, {"_id": 0}).sort("createdAt", ASCENDING).limit(limit))

    def notification_failed(self, key):
        """A try that may or may not have been saved, so the next one is sent as a retry."""
        self.notifications.update_one({"key": key}, {"$inc": {"attempts": 1}})

    def notification_done(self, key, status):
        """Sent, refused by notification_svc, or not_sent when it isn't set up."""
        self.notifications.update_one({"key": key, "status": "pending"}, {"$set": {"status": status}})
