import hashlib
import hmac
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ModerationUnavailable(Exception):
    """The moderation service is not configured or could not be reached."""


def _post(config, path, payload, timeout=5):
    """Send a signed request to the moderation service.

    Returns (status, body). Raises ModerationUnavailable if the moderation URL
    or secret is missing, or the service cannot be reached.
    """
    url = config.get("MODERATION_API_URL")
    secret = config.get("MODERATION_SHARED_SECRET")
    if not url or not secret:
        raise ModerationUnavailable("Moderation service is not configured")

    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    request = Request(
        url.rstrip("/") + path,
        data=body,
        headers={"Content-Type": "application/json", "X-Moderation-Signature": signature},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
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


def file_report(config, report):
    """File a report. Returns (status, body), or raises ModerationUnavailable."""
    return _post(config, "/internal/reports", report)


def get_send_blocks(config, user_id):
    """What may stop this person sending: {mutedUntil, suspendedAt}, each None if it does not apply.

    Raises ModerationUnavailable if the service cannot say.
    """
    status, body = _post(config, "/internal/can-send", {"userId": user_id}, timeout=2)
    if status != 200:
        raise ModerationUnavailable(f"Send check returned {status}")
    return body
