from enum import Enum

class ProposalStatus(Enum):
    PENDING = "Pending"
    ACCEPTED = "Accepted"
    REJECTED = "Rejected"
    PENDING_CONFIRMATION = "Pending_Confirmation"
    WITHDRAWN = "Withdrawn"