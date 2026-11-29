from moderation_svc.objects.ReportReason import ReportReason
from moderation_svc.objects.ReportSource import ReportSource
from moderation_svc.objects.ReportStatus import ReportStatus

class Report:
    def __init__(self, reportData: dict):
        self.id: str = reportData['id']
        self.source: ReportSource = ReportSource(reportData['source'])
        self.reporterId: str = reportData['reporterId']
        self.reportedUserId: str = reportData['reportedUserId']
        self.reporterUsername: str = reportData.get('reporterUsername')
        self.reportedUsername: str = reportData.get('reportedUsername')
        self.collegeId: str = reportData.get('collegeId')  # None routes to platform admins
        self.targetId: str = reportData['targetId']  # the message or review being reported
        self.chatId: str = reportData.get('chatId')  # only for message reports
        self.reason: ReportReason = ReportReason(reportData['reason'])
        self.details: str = reportData.get('details') or ""
        # Copy of the reported message: text, fileName and sentAt. Encrypted in the database.
        self.content: dict = reportData.get('content')
        self.status: ReportStatus = ReportStatus(reportData['status'])
        self.createdAt: str = reportData['createdAt']

    def to_dict(self):
        return {
            "id": self.id,
            "source": self.source.value,  # store the strings, not the Enums
            "reporterId": self.reporterId,
            "reportedUserId": self.reportedUserId,
            "reporterUsername": self.reporterUsername,
            "reportedUsername": self.reportedUsername,
            "collegeId": self.collegeId,
            "targetId": self.targetId,
            "chatId": self.chatId,
            "reason": self.reason.value,
            "details": self.details,
            "content": self.content,
            "status": self.status.value,
            "createdAt": self.createdAt,
        }
