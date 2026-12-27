from moderation_svc.objects.TicketLevel import TicketLevel
from moderation_svc.objects.TicketStatus import TicketStatus

class HelpTicket:
    """A request for help, from a student to their college's admins or a college admin to platform admins."""

    def __init__(self, ticketData: dict):
        self.id: str = ticketData['id']
        self.requesterId: str = ticketData['requesterId']
        self.requesterUsername: str = ticketData.get('requesterUsername')
        self.collegeId: str = ticketData['collegeId']  # the requester's college
        self.level: TicketLevel = TicketLevel(ticketData['level'])  # which admins answer it
        self.subject: str = ticketData['subject']
        self.status: TicketStatus = TicketStatus(ticketData['status'])
        # {authorId, authorUsername, fromAdmin, text, createdAt}. The first is the request itself.
        self.messages: list = list(ticketData.get('messages') or [])
        self.notes: list = list(ticketData.get('notes') or [])  # only admins see these, as on Ticket
        self.escalatedAt: str = ticketData.get('escalatedAt')
        self.resolution: dict = ticketData.get('resolution')  # {byId, byUsername, at}, and payment for disputes
        # For a session dispute: {sessionId, kind, tutorId, studentId, amount, stage, answerBy}. The payment is
        # held until it is resolved. A complaint's stage is tutor until the tutor rejects it, then admins.
        self.payment: dict = ticketData.get('payment')
        # For a ticket the payments service opened about refunds: {kind, people, count, sessionIds, chargeback}.
        # kind is person, pair or chargeback. Only admins see these; the requester is "automatic".
        self.automatic: dict = ticketData.get('automatic')
        self.createdAt: str = ticketData['createdAt']
        self.updatedAt: str = ticketData['updatedAt']

    def to_dict(self):
        return {
            "id": self.id,
            "requesterId": self.requesterId,
            "requesterUsername": self.requesterUsername,
            "collegeId": self.collegeId,
            "level": self.level.value,  # store the strings, not the Enums
            "subject": self.subject,
            "status": self.status.value,
            "messages": self.messages,
            "notes": self.notes,
            "escalatedAt": self.escalatedAt,
            "resolution": self.resolution,
            "payment": self.payment,
            "automatic": self.automatic,
            "createdAt": self.createdAt,
            "updatedAt": self.updatedAt,
        }
