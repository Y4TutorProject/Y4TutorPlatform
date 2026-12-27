import uuid
from urllib.parse import urljoin

from .Models.NotificationEvent import NotificationEvent
from .Models.NotificationDefinitions import (
    build_notification_content,
    channels_for,
    definition_for,
)
from .Models.NotificationType import NotificationType
from .send_email import send_email_notification


class NotificationService:
    """Apply notification policy before delegating persistence to the store."""

    def __init__(
        self,
        db,
        email_lookup=None,
        public_base_url="http://localhost:8080",
    ):
        self.db = db
        self.email_lookup = email_lookup
        self.public_base_url = public_base_url.rstrip("/") + "/"

    def send_notification(
        self,
        notification_type,
        recipient_id,
        recipient_role,
        recipient_email=None,
        actor_id=None,
        payload=None,
    ):
        """Create a notification using its type, recipient, and display context.

        Args:
            recipient_id: Stable ID of the recipient user.
            notification_type: Supported value from ``NotificationType``.
            recipient_role: Recipient role used to select the delivery policy.
            payload: Optional dictionary of template values. Supported values are
                ``actor_name``, ``student_name``, ``tutor_name``, ``session_title``,
                ``session_time``, ``session_date``, ``subject``, ``user_name``, and
                ``college_name``. For notifications without a fixed destination,
                ``link`` may be supplied as a relative path. Missing template
                values use defaults.
            recipient_email: Optional address; resolved by recipient ID when omitted.
            actor_id: Optional ID of the user who triggered the notification.

        Raises:
            ValueError: The notification type, payload, link, recipient email, or
                role/type pair is invalid.

        Returns:
            The saved notification.
        """
        try:
            notification_type = NotificationType(notification_type)
        except (TypeError, ValueError) as error:
            raise ValueError("notification_type is not supported") from error

        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise ValueError("payload must be a dictionary")
        payload = dict(payload)
        definition = definition_for(notification_type)
        if definition.link is not None:
            payload.pop("link", None)
            link = urljoin(self.public_base_url, definition.link.lstrip("/"))
        else:
            link = payload.pop("link", None)
            if link is not None and (
                not isinstance(link, str)
                or not link.startswith("/")
                or link.startswith("//")
            ):
                raise ValueError("link must be a relative path beginning with one '/'")
            if link is not None:
                link = urljoin(self.public_base_url, link.lstrip("/"))

        channels = channels_for(recipient_role, notification_type)
        if not channels:
            raise ValueError("No channels enabled for this notification type and role.")
        if definition.role_bodies:
            payload["recipient_role"] = getattr(recipient_role, "value", recipient_role)
        if "email" in channels:
            if recipient_email is None and self.email_lookup is not None:
                recipient_email = self.email_lookup(recipient_id)
            if not isinstance(recipient_email, str) or not recipient_email.strip():
                raise ValueError("recipient_email is required for email notifications.")

        notification = None
        if "center" in channels:
            event = NotificationEvent(
                event_id=str(uuid.uuid4()),
                notification_type=notification_type,
                recipient_id=recipient_id,
                recipient_role=recipient_role,
                payload=payload,
                link=link,
                actor_id=actor_id,
            )
            notification = self.db.save_event(event)
        if "email" in channels:
            email_payload = {**payload, "link": link}
            subject, body = build_notification_content(
                notification_type,
                email_payload,
            )
            send_email_notification(recipient_email, subject, body)
        if notification is not None:
            return notification
        if "email" in channels:
            return {"email_sent": True}
        raise RuntimeError("Notification policy returned no supported delivery channel")

    def get_notifications(
        self,
        recipient_id,
        unread_only=False,
        page=1,
        per_page=20,
    ):
        return self.db.list_for_user(
            recipient_id,
            unread_only=unread_only,
            page=page,
            per_page=per_page,
        )
