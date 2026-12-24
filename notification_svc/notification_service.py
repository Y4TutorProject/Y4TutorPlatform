import uuid

from pymongo import message

from notification_svc.Models.NotificationEvent import NotificationEvent
from notification_svc.Models.NotificationPolicy import channels_for
from notification_svc.Models.NotificationType import NotificationType
from .utils import send_email_notification
from .Models.NotificationBody import build_notification_content


class NotificationService:
    """Apply notification policy before delegating persistence to the store."""

    def __init__(self, db):
        self.db = db

    def send_notification(
        self,
        user_id,
        notification_type,
        role,
        actor_id=None,
        actor_name=None,
        group_key=None,
    ):
        """Validate and save a notification event for the recipient."""
        try:
            notification_type = NotificationType(notification_type)
        except (TypeError, ValueError) as error:
            raise ValueError("notification_type is not supported") from error

        title, body = build_notification_content(notification_type, message)
        actor_name = actor_name if actor_name is not None else message.get("actor_name")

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
            actor_id=actor_id,
            actor_name=actor_name,
            student_name=message.get("student_name"),
            tutor_name=message.get("tutor_name"),
            session_title=message.get("session_title"),
            session_time=message.get("session_time"),
            session_date=message.get("session_date"),
        )
        if "center" in channels:
            return self.db.save_event(event)
        if "email" in channels:
            return send_email_notification(user_id, message)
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
