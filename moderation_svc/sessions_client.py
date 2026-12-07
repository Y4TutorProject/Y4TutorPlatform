import hashlib
import hmac
import json
from urllib.error import URLError
from urllib.request import Request, urlopen


class SessionsUnavailable(Exception):
    """The sessions service is not configured or could not cancel the sessions."""


class SessionsClient:
    """Cancels sessions after a ban or tutor removal (YGPT-116). Requests are signed like reports."""

    def __init__(self, url, secret):
        self.url = url
        self.secret = secret

    def cancel_upcoming(self, user_id, ticket_id, tutor_only):
        """Cancel someone's upcoming sessions, or only the ones they teach.

        Returns every session cancelled for this ticket, including by an earlier
        attempt. Raises SessionsUnavailable if that cannot be confirmed.
        """
        if not self.url or not self.secret:
            raise SessionsUnavailable("Sessions service is not configured")
        body = json.dumps({"userId": user_id, "ticketId": ticket_id, "tutorOnly": tutor_only}).encode("utf-8")
        signature = hmac.new(self.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        request = Request(self.url.rstrip("/") + "/internal/cancel-upcoming", data=body, method="POST",
                          headers={"Content-Type": "application/json", "X-Moderation-Signature": signature})
        try:
            with urlopen(request, timeout=10) as response:
                return json.load(response)["sessions"]
        except (URLError, OSError, ValueError, KeyError, TypeError) as error:
            raise SessionsUnavailable(str(error)) from None
