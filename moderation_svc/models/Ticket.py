from moderation_svc.objects.ReportSource import ReportSource
from moderation_svc.objects.TicketLevel import TicketLevel
from moderation_svc.objects.TicketStatus import TicketStatus

class Ticket:
    """One ticket per reported message or review. Every report about it joins the ticket."""

    def __init__(self, ticketData: dict):
        self.id: str = ticketData['id']
        self.source: ReportSource = ReportSource(ticketData['source'])
        self.targetId: str = ticketData['targetId']
        self.chatId: str = ticketData.get('chatId')
        self.reportedUserId: str = ticketData['reportedUserId']
        self.reportedUsername: str = ticketData.get('reportedUsername')
        self.collegeId: str = ticketData.get('collegeId')
        self.level: TicketLevel = TicketLevel(ticketData['level'])
        self.status: TicketStatus = TicketStatus(ticketData['status'])
        self.reportIds: list = list(ticketData.get('reportIds') or [])
        self.reasons: list = list(ticketData.get('reasons') or [])  # each reason given, once
        self.notes: list = list(ticketData.get('notes') or [])  # {authorId, authorUsername, text, createdAt}
        self.escalatedAt: str = ticketData.get('escalatedAt')
        self.resolution: dict = ticketData.get('resolution')  # {byId, byUsername, action, userMessage, mutedUntil, suspendedUser, at}, and unmutedAt, unmutedByUsername or undoneAt, undoneByUsername
        self.createdAt: str = ticketData['createdAt']
        self.updatedAt: str = ticketData['updatedAt']

    def to_dict(self):
        return {
            "id": self.id,
            "source": self.source.value,  # store the strings, not the Enums
            "targetId": self.targetId,
            "chatId": self.chatId,
            "reportedUserId": self.reportedUserId,
            "reportedUsername": self.reportedUsername,
            "collegeId": self.collegeId,
            "level": self.level.value,
            "status": self.status.value,
            "reportIds": self.reportIds,
            "reportCount": len(self.reportIds),
            "reasons": self.reasons,
            "notes": self.notes,
            "escalatedAt": self.escalatedAt,
            "resolution": self.resolution,
            "createdAt": self.createdAt,
            "updatedAt": self.updatedAt,
        }
