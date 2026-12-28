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
        return self._post("/internal/payments/confirm", {"proposalId": session_id})

    def reschedule_paid(self, session_id, at, price):
        """Returns True if the session moved to the new time it was paid for, or False if it cannot."""
        return self._post("/internal/payments/reschedule-paid", {"sessionId": session_id, "at": at, "price": price})

    def _post(self, path, payload):
        if not self.url or not self.secret:
            raise SessionsUnavailable("Sessions service is not configured")
        body = json.dumps(payload).encode("utf-8")
        signature = hmac.new(self.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        try:
            response = requests.post(
                self.url.rstrip("/") + path, data=body, timeout=10,
                headers={"Content-Type": "application/json", "X-Payments-Signature": signature},
            )
        except requests.RequestException as error:
            raise SessionsUnavailable(type(error).__name__) from None
        if response.status_code in (200, 201):
            return True
        if response.status_code in (400, 404, 409):
            return False
        raise SessionsUnavailable(f"HTTP {response.status_code}")
