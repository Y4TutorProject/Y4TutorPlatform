import hashlib
import hmac
import json

import requests


class ModerationUnavailable(Exception):
    """The moderation service is not configured or did not answer."""


class ModerationClient:
    """Closes a complaint's help ticket when the tutor did not answer in time. Signed like moderation's own requests."""

    def __init__(self, url, secret):
        self.url = url
        self.secret = secret

    def complaint_unanswered(self, ticket_id):
        if not self.url or not self.secret:
            raise ModerationUnavailable("Moderation service is not configured")
        body = json.dumps({"ticketId": ticket_id}).encode()
        signature = hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()
        try:
            response = requests.post(self.url.rstrip("/") + "/internal/session-disputes/unanswered", data=body,
                                     headers={"Content-Type": "application/json", "X-Moderation-Signature": signature},
                                     timeout=10)
        except requests.RequestException as error:
            raise ModerationUnavailable(type(error).__name__) from None
        if response.status_code != 200:
            raise ModerationUnavailable(f"HTTP {response.status_code}")
