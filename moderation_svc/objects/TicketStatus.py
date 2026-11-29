from enum import Enum

class TicketStatus(Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


# Tickets that are still being worked on. New reports join these.
ACTIVE_STATUSES = (TicketStatus.OPEN, TicketStatus.IN_PROGRESS)
