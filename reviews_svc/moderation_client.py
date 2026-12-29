"""Sends review reports and automatic review alerts to moderation_svc, signed with
MODERATION_SHARED_SECRET (YGPT-89)."""
import hashlib
import hmac
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ModerationUnavailable(Exception):
    """moderation_svc could not be reached or gave no usable answer."""


class ModerationClient:
    def __init__(self, base_url, secret):
        self.base_url = (base_url or "").rstrip("/")
        self.secret = secret or ""

    def post(self, path, payload):
        """POST a signed request. Returns (status code, JSON body)."""
        if not self.base_url or not self.secret:
            raise ModerationUnavailable("MODERATION_API_URL and MODERATION_SHARED_SECRET must be set")
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        signature = hmac.new(self.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        request = Request(self.base_url + path, data=body, method="POST", headers={
            "Content-Type": "application/json", "X-Moderation-Signature": signature})
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            # Refusals such as 409 and 429 carry a message to pass on.
            try:
                return error.code, json.load(error)
            except ValueError:
                return error.code, {}
        except (URLError, OSError, ValueError) as error:
            raise ModerationUnavailable(type(error).__name__) from error
