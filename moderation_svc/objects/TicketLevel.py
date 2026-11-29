from enum import Enum

class TicketLevel(Enum):
    COLLEGE = "college"    # handled by the college's admins
    PLATFORM = "platform"  # escalated, or the report had no college
