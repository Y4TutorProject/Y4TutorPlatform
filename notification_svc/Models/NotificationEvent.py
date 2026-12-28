"""NotificationEvent dataclass representing a notification event."""

from dataclasses import dataclass, field
from typing import Any

from .NotificationType import NotificationType

@dataclass(frozen=True)
class NotificationEvent:
    event_id: str
    notification_type: NotificationType
    recipient_id: str
    recipient_role: str
    payload: dict[str, Any] = field(default_factory=dict)
    link: str | None = None
    actor_id: str | None = None

    def __post_init__(self):
        if not isinstance(self.event_id, str) or not self.event_id.strip():
            raise ValueError("event_id must be a non-empty string")
        if not isinstance(self.recipient_id, str) or not self.recipient_id.strip():
            raise ValueError("recipient_id must be a non-empty string")
        if not isinstance(self.recipient_role, str) or not self.recipient_role.strip():
            raise ValueError("recipient_role must be a non-empty string")
        if self.link is not None and not isinstance(self.link, str):
            raise ValueError("link must be a string or None")
        if self.actor_id is not None and not isinstance(self.actor_id, str):
            raise ValueError("actor_id must be a string or None")
        if not isinstance(self.payload, dict):
            raise ValueError("payload must be a dictionary")
        try:
            normalized_type = NotificationType(self.notification_type)
        except (TypeError, ValueError) as error:
            raise ValueError("notification_type is not supported") from error
        object.__setattr__(self, "notification_type", normalized_type)
        object.__setattr__(self, "payload", dict(self.payload))