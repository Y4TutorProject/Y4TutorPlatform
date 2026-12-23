from dataclasses import dataclass, field
from typing import Any

from notification_svc.Models.NotificationType import NotificationType


@dataclass(frozen=True)
class NotificationEvent:
    event_id: str
    notification_type: NotificationType
    recipient_id: str
    recipient_role: str
    group_key: str | None = None
    link: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    actor_id: str | None = None

    def __post_init__(self):
        if not isinstance(self.event_id, str) or not self.event_id.strip():
            raise ValueError("event_id must be a non-empty string")
        if not isinstance(self.recipient_id, str) or not self.recipient_id.strip():
            raise ValueError("recipient_id must be a non-empty string")
        if not isinstance(self.recipient_role, str) or not self.recipient_role.strip():
            raise ValueError("recipient_role must be a non-empty string")
        if self.group_key is not None and not isinstance(self.group_key, str):
            raise ValueError("group_key must be a string or None")
        if self.link is not None and not isinstance(self.link, str):
            raise ValueError("link must be a string or None")
        if self.actor_id is not None and not isinstance(self.actor_id, str):
            raise ValueError("actor_id must be a string or None")
        try:
            normalized_type = NotificationType(self.notification_type)
        except (TypeError, ValueError) as error:
            raise ValueError("notification_type is not supported") from error
        if not isinstance(self.payload, dict):
            raise ValueError("payload must be a dictionary")
        object.__setattr__(self, "notification_type", normalized_type)