import hashlib
import hmac
import json
from urllib.error import URLError
from urllib.request import Request, urlopen


class ReviewsUnavailable(Exception):
    """The reviews service is not configured or could not hide the review."""


class ReviewsClient:
    """Hides a reported review when an admin resolves its ticket (YGPT-89). Signed like reports."""

    def __init__(self, url, secret):
        self.url = url
        self.secret = secret

    def hide(self, review_id, ticket_id):
        """Hide a review. Hiding one already hidden is fine. Raises ReviewsUnavailable if it wasn't confirmed."""
        if not self.url or not self.secret:
            raise ReviewsUnavailable("Reviews service is not configured")
        body = json.dumps({"ticketId": ticket_id}).encode("utf-8")
        signature = hmac.new(self.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        path = f"/internal/reviews/{review_id}/hide"
        request = Request(self.url.rstrip("/") + path, data=body, method="POST",
                          headers={"Content-Type": "application/json", "X-Moderation-Signature": signature})
        try:
            with urlopen(request, timeout=10) as response:
                if json.load(response).get("hidden") is not True:
                    raise ValueError("Review was not hidden")
        except (URLError, OSError, ValueError, TypeError) as error:
            raise ReviewsUnavailable(str(error)) from None
