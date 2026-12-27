import hashlib
import hmac
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class PaymentsUnavailable(Exception):
    """The payments service is not configured or did not answer."""


class PaymentRefused(Exception):
    """The payments service answered, but would not make the change."""


class PaymentsClient:
    """Holds and releases session payments for disputes (YGPT-93). Requests are signed like reports."""

    def __init__(self, url, secret):
        self.url = url
        self.secret = secret

    def open_dispute(self, session_id, user_id, ticket_id):
        """Hold the payment. Returns its details, or raises PaymentRefused if this person cannot dispute it."""
        return self._post("/internal/disputes", {"sessionId": session_id, "userId": user_id, "ticketId": ticket_id})

    def answer_complaint(self, session_id, ticket_id, accept):
        return self._post("/internal/complaints/answer", {"sessionId": session_id, "ticketId": ticket_id, "accept": accept})

    def refund_history(self, user_ids):
        """Each person's refunds, complaints and chargebacks, for admins."""
        return self._post("/internal/refund-history", {"userIds": user_ids})["people"]

    def resolve_dispute(self, session_id, ticket_id, outcome, refund_amount):
        return self._post("/internal/disputes/resolve", {
            "sessionId": session_id, "ticketId": ticket_id, "outcome": outcome, "refundAmount": refund_amount})

    def _post(self, path, payload):
        if not self.url or not self.secret:
            raise PaymentsUnavailable("Payments service is not configured")
        body = json.dumps(payload).encode("utf-8")
        signature = hmac.new(self.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        request = Request(self.url.rstrip("/") + path, data=body, method="POST",
                          headers={"Content-Type": "application/json", "X-Moderation-Signature": signature})
        try:
            with urlopen(request, timeout=10) as response:
                return json.load(response)
        except HTTPError as error:
            with error:
                if error.code in (400, 409):
                    raise PaymentRefused(json.load(error).get("error", "Refused")) from None
            raise PaymentsUnavailable(f"HTTP {error.code}") from None
        except (URLError, OSError, ValueError) as error:
            raise PaymentsUnavailable(str(error)) from None
