import hashlib
import hmac
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ModerationUnavailable(Exception):
    """The moderation service is not configured or could not be reached."""


def file_report(config, report):
    """Send a signed report to the moderation service.

    Returns (status, body). Raises ModerationUnavailable if the moderation URL
    or secret is missing, or the service cannot be reached.
    """
    url = config.get("MODERATION_API_URL")
    secret = config.get("MODERATION_SHARED_SECRET")
    if not url or not secret:
        raise ModerationUnavailable("Moderation service is not configured")

    body = json.dumps(report, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    request = Request(
        url.rstrip("/") + "/internal/reports",
        data=body,
        headers={"Content-Type": "application/json", "X-Moderation-Signature": signature},
        method="POST",
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        try:
            return error.code, json.load(error)
        except ValueError:
            return error.code, {}
        finally:
            error.close()
    except (URLError, OSError, ValueError) as error:
        raise ModerationUnavailable(str(error)) from None
