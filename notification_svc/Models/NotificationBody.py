from .NotificationDefinitions import (
    DEFAULT_PAYLOAD_VALUES,
    NOTIFICATION_DEFINITIONS,
    build_notification_content,
)


NOTIFICATION_TEMPLATES = {
    notification_type: (definition.title, definition.body)
    for notification_type, definition in NOTIFICATION_DEFINITIONS.items()
}

__all__ = [
    "DEFAULT_PAYLOAD_VALUES",
    "NOTIFICATION_TEMPLATES",
    "build_notification_content",
]
