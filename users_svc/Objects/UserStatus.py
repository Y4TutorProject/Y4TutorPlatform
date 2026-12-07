from enum import Enum

class UserStatus(Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"
    BANNED = "banned"
    MARKED_FOR_DELETION = "marked_for_deletion"
    PENDING_VERIFICATION = "pending_verification"
