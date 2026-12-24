import os
from datetime import datetime, timezone
from typing import Optional

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ASCENDING, DESCENDING, MongoClient

from notification_svc.Models.NotificationEvent import NotificationEvent
from notification_svc.Models.NotificationStore import NotificationStore
from notification_svc.Models.NotificationType import NotificationType
from notification_svc.Objects.Notification import Notification


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_object_id(value: str) -> Optional[ObjectId]:
    if not isinstance(value, str):
        return None
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


def _serialize(doc: dict) -> dict:
    return Notification.from_document(doc).to_dict()


class MongoNotificationDAO(NotificationStore):
    """MongoDB-backed notification store."""

    def __init__(
        self,
        collection=None,
        uri: Optional[str] = None,
        db_name: Optional[str] = None,
        collection_name: Optional[str] = None,
    ):
        self.client = None
        if collection is None:
            self.client = MongoClient(
                uri or os.environ["MONGO_URI"],
                serverSelectionTimeoutMS=5000,
            )
            self.db = self.client[
                db_name or os.getenv("MONGO_DB_NAME", "notification_db")
            ]
            collection = self.db[
                collection_name
                or os.getenv("MONGO_COLLECTION_NAME", "notifications")
            ]
        else:
            self.db = getattr(collection, "database", None)
        self.col = collection

    def connect_to_database(self) -> bool:
        if self.client is not None:
            self.client.admin.command("ping")
        return True

    def ensure_indexes(self) -> None:
        self.col.create_index([("recipient_id", ASCENDING), ("created_at", DESCENDING)])
        self.col.create_index(
            [
                ("recipient_id", ASCENDING),
                ("read_at", ASCENDING),
                ("created_at", DESCENDING),
            ]
        )
        self.col.create_index(
            [("recipient_id", ASCENDING), ("group_key", ASCENDING), ("read_at", ASCENDING)]
        )

    def create_many(
        self,
        recipient_ids,
        type,
        title,
        body="",
        payload=None,
        actor_id=None,
        link=None,
    ) -> list[dict]:
        if not isinstance(recipient_ids, list):
            raise ValueError("recipient_ids must be a list")
        if any(
            not isinstance(recipient_id, str) or not recipient_id.strip()
            for recipient_id in recipient_ids
        ):
            raise ValueError("recipient_ids must contain non-empty strings")
        unique_ids = list(dict.fromkeys(recipient_ids))
        if not unique_ids:
            return []
        try:
            normalized_type = NotificationType(type).value
        except (TypeError, ValueError) as error:
            raise ValueError("type is not a supported notification type") from error
        if not isinstance(title, str) or not title.strip():
            raise ValueError("title must be a non-empty string")
        if not isinstance(body, str):
            raise ValueError("body must be a string")
        if payload is not None and not isinstance(payload, dict):
            raise ValueError("payload must be a dictionary")
        if actor_id is not None and not isinstance(actor_id, str):
            raise ValueError("actor_id must be a string or None")
        if link is not None and not isinstance(link, str):
            raise ValueError("link must be a string or None")
        if link is not None and (not link.startswith("/") or link.startswith("//")):
            raise ValueError("link must be a relative path beginning with one '/'")

        now = _now()
        docs = [
            {
                "recipient_id": recipient_id,
                "actor_id": str(actor_id) if actor_id else None,
                "type": normalized_type,
                "title": title,
                "body": body,
                "link": link,
                "payload": payload if payload is not None else {},
                "read_at": None,
                "created_at": now,
            }
            for recipient_id in unique_ids
        ]
        result = self.col.insert_many(docs)
        for doc, inserted_id in zip(docs, result.inserted_ids):
            doc["_id"] = inserted_id
        return [_serialize(doc) for doc in docs]

    def save_event(self, event: NotificationEvent) -> dict:
        now = _now()
        group_key = event.group_key or event.event_id
        notification_type = getattr(event.notification_type, "value", event.notification_type)
        content = {
            key: value
            for key, value in {
                "actor_name": event.actor_name,
                "student_name": event.student_name,
                "tutor_name": event.tutor_name,
                "session_title": event.session_title,
                "session_time": event.session_time,
                "session_date": event.session_date,
            }.items()
            if value is not None
        }
        self.col.update_one(
            {
                "recipient_id": str(event.recipient_id),
                "group_key": group_key,
                "read_at": None,
            },
            {
                "$setOnInsert": {
                    "recipient_id": str(event.recipient_id),
                    "group_key": group_key,
                    "read_at": None,
                    "created_at": now,
                    "count": 0,
                },
                "$set": {
                    "event_id": event.event_id,
                    "type": str(notification_type),
                    "link": event.link,
                    "payload": content,
                    "actor_id": str(event.actor_id) if event.actor_id else None,
                    "updated_at": now,
                },
                "$unset": {"title": "", "body": ""},
                "$inc": {"count": 1},
            },
            upsert=True,
        )
        doc = self.col.find_one(
            {
                "recipient_id": str(event.recipient_id),
                "group_key": group_key,
                "read_at": None,
            }
        )
        if doc is None:
            raise RuntimeError("Notification event was not saved")
        return _serialize(doc)

    def get(self, notification_id):
        object_id = _to_object_id(notification_id)
        if object_id is None:
            return None
        doc = self.col.find_one({"_id": object_id})
        return _serialize(doc) if doc else None

    def list_for_user(self, user_id, unread_only=False, page=1, per_page=20):
        if page < 1 or per_page < 1:
            raise ValueError("page and per_page must be positive")
        query = {"recipient_id": str(user_id)}
        if unread_only:
            query["read_at"] = None

        total = self.col.count_documents(query)
        cursor = (
            self.col.find(query)
            .sort("created_at", DESCENDING)
            .skip((page - 1) * per_page)
            .limit(per_page)
        )
        return {
            "items": [_serialize(doc) for doc in cursor],
            "total": total,
            "page": page,
            "per_page": per_page,
            "has_next": page * per_page < total,
        }

    def unread_count(self, user_id):
        return self.col.count_documents(
            {"recipient_id": str(user_id), "read_at": None}
        )

    def mark_read(self, notification_id, user_id):
        object_id = _to_object_id(notification_id)
        if object_id is None:
            return False
        result = self.col.update_one(
            {
                "_id": object_id,
                "recipient_id": str(user_id),
                "read_at": None,
            },
            {"$set": {"read_at": _now()}},
        )
        return result.modified_count == 1

    def mark_all_read(self, user_id):
        result = self.col.update_many(
            {"recipient_id": str(user_id), "read_at": None},
            {"$set": {"read_at": _now()}},
        )
        return result.modified_count


def save_notification(col, event: NotificationEvent):
    """Compatibility helper for callers that already have a collection."""
    return MongoNotificationDAO(collection=col).save_event(event)


def get_user_notifications(col, user_id):
    docs = col.find({"recipient_id": str(user_id)}).sort("created_at", DESCENDING)
    return [_serialize(doc) for doc in docs]