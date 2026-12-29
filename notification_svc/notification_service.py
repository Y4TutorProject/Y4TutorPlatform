import logging
import re
import uuid
from string import Formatter
from urllib.parse import urljoin

from pymongo.errors import PyMongoError

from .Models.NotificationEvent import NotificationEvent
from .Models.NotificationDefinitions import (
    build_notification_content,
    channels_for,
    definition_for,
)
from .Models.NotificationType import NotificationType
from .notifications_dao.mongo_notification_dao import BatchConflictError
from .send_email import send_email_notification

logger = logging.getLogger(__name__)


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
                ``session_time``, ``session_date``, ``module_name``, ``user_name``, and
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

        definition = definition_for(notification_type)
        payload, link = self._prepare_payload_and_link(payload, definition)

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

    def _prepare_payload_and_link(self, payload, definition):
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise ValueError("payload must be a dictionary")
        payload = dict(payload)
        if definition.link is not None:
            payload.pop("link", None)
            values = {}
            for _, field, format_spec, conversion in Formatter().parse(definition.link):
                if field is None:
                    continue
                if not field.isidentifier() or format_spec or conversion:
                    raise ValueError("Invalid notification link template")
                value = payload.get(field)
                if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
                    raise ValueError(
                        f"{field} is required and must contain only letters, digits, '-' or '_'"
                    )
                values[field] = value
            link = urljoin(self.public_base_url, definition.link.format_map(values).lstrip("/"))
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
        return payload, link

    def send_notification_batch(
        self, notification_type, batch_id, recipient_ids, recipient_role,
        actor_id=None, payload=None,
    ):
        if not isinstance(batch_id, str) or not batch_id.strip():
            raise ValueError("batch_id must be a non-empty string")
        if not isinstance(recipient_ids, list) or any(
            not isinstance(recipient_id, str) or not recipient_id.strip()
            for recipient_id in recipient_ids
        ):
            raise ValueError("recipient_ids must be a list of non-empty strings")
        if actor_id is not None and not isinstance(actor_id, str):
            raise ValueError("actor_id must be a string or None")
        if not isinstance(recipient_role, str) or not recipient_role.strip():
            raise ValueError("recipient_role must be a non-empty string")
        try:
            notification_type = NotificationType(notification_type)
        except (TypeError, ValueError) as error:
            raise ValueError("notification_type is not supported") from error
        definition = definition_for(notification_type)
        payload, link = self._prepare_payload_and_link(payload, definition)
        channels = channels_for(recipient_role, notification_type)
        if not channels:
            raise ValueError("No channels enabled for this notification type and role.")
        if definition.role_bodies:
            payload["recipient_role"] = recipient_role
        build_notification_content(notification_type, {**payload, "link": link})

        succeeded, failed, conflicted = [], [], []
        for recipient_id in dict.fromkeys(recipient_ids):
            event = NotificationEvent(
                event_id=str(uuid.uuid4()),
                notification_type=notification_type,
                recipient_id=recipient_id,
                recipient_role=recipient_role,
                payload=payload,
                link=link,
                actor_id=actor_id,
            )
            try:
                self.db.save_batch_event(event, batch_id, email="email" in channels)
            except BatchConflictError:
                logger.warning("Batch ID reused with different notification details")
                conflicted.append(recipient_id)
            except PyMongoError:
                logger.exception("Could not queue batch notification")
                failed.append(recipient_id)
            else:
                succeeded.append(recipient_id)
        return {"succeeded": succeeded, "failed": failed, "conflicted": conflicted}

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
