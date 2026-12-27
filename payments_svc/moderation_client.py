import hashlib
import hmac
import json

import requests


class ModerationUnavailable(Exception):
    """The moderation service is not configured or did not answer."""


class ModerationClient:
    """Closes unanswered complaints and opens automatic tickets about refunds. Signed like moderation's own requests."""

    def __init__(self, url, secret):
        self.url = url
        self.secret = secret

    def refund_alert(self, alert):
        """Open the automatic ticket for an alert. Asking again for the same alert opens nothing new."""
        self._post("/internal/refund-alerts", {field: alert.get(field) for field in (
            "id", "kind", "people", "count", "sessionIds", "collegeId", "chargeback")})

    def complaint_unanswered(self, ticket_id):
        self._post("/internal/session-disputes/unanswered", {"ticketId": ticket_id})

    def _post(self, path, payload):
        if not self.url or not self.secret:
            raise ModerationUnavailable("Moderation service is not configured")
        body = json.dumps(payload).encode()
        signature = hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()
        try:
            response = requests.post(self.url.rstrip("/") + path, data=body,
                                     headers={"Content-Type": "application/json", "X-Moderation-Signature": signature},
                                     timeout=10)
        except requests.RequestException as error:
            raise ModerationUnavailable(type(error).__name__) from None
        if response.status_code != 200:
            raise ModerationUnavailable(f"HTTP {response.status_code}")
