import hashlib
import hmac
import json

import requests


class SessionsUnavailable(Exception):
    """The sessions service is not configured or could not answer."""


class SessionsClient:
    """Asks sessions_svc to create a session once it has been paid for."""

    def __init__(self, url, secret):
        self.url = url
        self.secret = secret

    def confirm(self, session_id):
        """Returns True if the session is booked, or False if it can no longer be booked."""
        if not self.url or not self.secret:
            raise SessionsUnavailable("Sessions service is not configured")
        body = json.dumps({"proposalId": session_id}).encode("utf-8")
        signature = hmac.new(self.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        try:
            response = requests.post(
                self.url.rstrip("/") + "/internal/payments/confirm", data=body, timeout=10,
                headers={"Content-Type": "application/json", "X-Payments-Signature": signature},
            )
        except requests.RequestException as error:
            raise SessionsUnavailable(type(error).__name__) from None
        if response.status_code in (200, 201):
            return True
        if response.status_code in (404, 409):
            return False
        raise SessionsUnavailable(f"HTTP {response.status_code}")
