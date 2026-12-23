from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from notification_svc.Models.NotificationBody import build_notification_content
from notification_svc.Models.NotificationType import NotificationType


def _datetime(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime):
        raise ValueError("notification timestamps must be datetime values")
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _isoformat(value):
    value = _datetime(value)
    return value.isoformat() if value is not None else None


@dataclass
class Notification:
    recipient_id: str
    notification_type: NotificationType | str
    title: str = ""
    notification_id: str | None = None
    actor_id: str | None = None
    body: str = ""
    link: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    read_at: datetime | str | None = None
    created_at: datetime | str = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime | str | None = None
    event_id: str | None = None
    group_key: str | None = None
    count: int = 1

    def __post_init__(self):
        if not isinstance(self.recipient_id, str) or not self.recipient_id.strip():
            raise ValueError("recipient_id must be a non-empty string")
        try:
            self.notification_type = NotificationType(self.notification_type)
        except (TypeError, ValueError) as error:
            raise ValueError("notification_type is not supported") from error
        if not isinstance(self.title, str):
            raise ValueError("title must be a string")
        if not isinstance(self.body, str):
            raise ValueError("body must be a string")
        if not isinstance(self.payload, dict):
            raise ValueError("payload must be a dictionary")
        if self.actor_id is not None and not isinstance(self.actor_id, str):
            raise ValueError("actor_id must be a string or None")
        if self.link is not None and not isinstance(self.link, str):
            raise ValueError("link must be a string or None")
        if self.event_id is not None and not isinstance(self.event_id, str):
            raise ValueError("event_id must be a string or None")
        if self.group_key is not None and not isinstance(self.group_key, str):
            raise ValueError("group_key must be a string or None")
        if type(self.count) is not int or self.count < 1:
            raise ValueError("count must be a positive integer")
        self.read_at = _datetime(self.read_at)
        self.created_at = _datetime(self.created_at)
        self.updated_at = _datetime(self.updated_at)
        self.payload = dict(self.payload)

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

    def to_dict(self) -> dict:
        return {
            "id": str(self.notification_id) if self.notification_id is not None else None,
            "recipient_id": self.recipient_id,
            "actor_id": self.actor_id,
            "type": self.notification_type.value,
            "title": self.title,
            "body": self.body,
            "link": self.link,
            "payload": dict(self.payload),
            "read_at": _isoformat(self.read_at),
            "created_at": _isoformat(self.created_at),
            "updated_at": _isoformat(self.updated_at),
            "event_id": self.event_id,
            "group_key": self.group_key,
            "count": self.count,
        }

    @classmethod
    def from_document(cls, document: dict) -> "Notification":
        notification_type = NotificationType(document["type"])
        payload = document.get("payload", {})
        if "event_id" in document:
            title, body = build_notification_content(notification_type, payload)
        else:
            title = document.get("title", "")
            body = document.get("body", "")
        return cls(
            notification_id=document.get("id", document.get("_id")),
            recipient_id=document["recipient_id"],
            actor_id=document.get("actor_id"),
            notification_type=notification_type,
            title=title,
            body=body,
            link=document.get("link"),
            payload=payload,
            read_at=document.get("read_at"),
            created_at=document["created_at"],
            updated_at=document.get("updated_at"),
            event_id=document.get("event_id"),
            group_key=document.get("group_key"),
            count=document.get("count", 1),
        )
