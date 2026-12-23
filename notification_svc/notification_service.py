import uuid

from notification_svc.Models.NotificationEvent import NotificationEvent
from notification_svc.Models.NotificationPolicy import channels_for
from notification_svc.Models.NotificationType import NotificationType


class NotificationService:
    """Apply notification policy before delegating persistence to the store."""

    def __init__(self, db):
        self.db = db

    def send_notification(
        self,
        user_id,
        message,
        notification_type,
        role,
        actor_id=None,
        group_key=None,
    ):
        if not isinstance(message, dict):
            raise ValueError("message must be a dictionary")
        payload = message.get("payload", {})
        if not isinstance(payload, dict):
            raise ValueError("message payload must be a dictionary")

        try:
            notification_type = NotificationType(notification_type)
        except (TypeError, ValueError) as error:
            raise ValueError("notification_type is not supported") from error

        channels = channels_for(role, notification_type)
        if not channels:
            raise ValueError("No channels enabled for this notification type and role.")
        unsupported_channels = set(channels) - {"center"}
        if unsupported_channels:
            raise NotImplementedError(
                "Notification channels are not implemented: "
                + ", ".join(sorted(unsupported_channels))
            )

        link = message.get("link")
        if link is not None and (
            not isinstance(link, str)
            or not link.startswith("/")
            or link.startswith("//")
        ):
            raise ValueError("link must be a relative path beginning with one '/'")

        event = NotificationEvent(
            event_id=str(uuid.uuid4()),
            notification_type=notification_type,
            recipient_id=user_id,
            recipient_role=role,
            group_key=group_key,
            link=link,
            payload=payload,
            actor_id=actor_id,
        )
        if "center" in channels:
            return self.db.save_event(event)
        raise RuntimeError("Notification policy returned no supported delivery channel")

    def get_notifications(
        self,
        user_id,
        unread_only=False,
        page=1,
        per_page=20,
    ):
        return self.db.list_for_user(
            user_id,
            unread_only=unread_only,
            page=page,
            per_page=per_page,
        )
