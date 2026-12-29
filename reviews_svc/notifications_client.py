"""Sends notifications to the dashboard's /internal/notifications route, which passes them on
to notification_svc (decision 038). Requests are signed with NOTIFICATIONS_SHARED_SECRET.
Dates are written out here, in Irish time.
"""
import hashlib
import hmac
import json
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    LOCAL_TIME = ZoneInfo("Europe/Dublin")
except ZoneInfoNotFoundError:
    LOCAL_TIME = timezone.utc


class NotificationsUnavailable(Exception):
    """The dashboard or notification_svc could not be reached or had an error, so try again later."""


class NotificationsClient:
    def __init__(self, dashboard_url, secret):
        self.base_url = (dashboard_url or "").rstrip("/")
        self.secret = secret or ""

    @property
    def configured(self):
        return bool(self.base_url and self.secret)

    def send(self, key, kind, recipient_id, role, payload, retry=False):
        """Returns True if it was saved, now or by an earlier try, or False if it was refused.
        Raises NotificationsUnavailable if it should be tried again, with retry=True."""
        if not self.configured:
            raise NotificationsUnavailable("DASHBOARD_API_URL and NOTIFICATIONS_SHARED_SECRET must be set")
        body = json.dumps({"key": key, "type": kind, "recipientId": recipient_id, "role": role,
                           "payload": payload, "retry": retry}, separators=(",", ":")).encode("utf-8")
        signature = hmac.new(self.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        request = Request(f"{self.base_url}/internal/notifications", data=body, method="POST", headers={
            "Content-Type": "application/json", "X-Service-Signature": signature})
        try:
            with urlopen(request, timeout=10):
                return True
        except HTTPError as error:
            # 401 means the secrets don't match, which is fixed by setting them, so keep it.
            if 400 <= error.code < 500 and error.code != 401:
                return False
            raise NotificationsUnavailable(f"HTTP {error.code}") from error
        except (URLError, OSError) as error:
            raise NotificationsUnavailable(type(error).__name__) from error


def _local(when):
    try:
        moment = datetime.fromisoformat(when)
    except (TypeError, ValueError):
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(LOCAL_TIME)


def session_when(start_time):
    """{session_date, session_time} for a start time, such as 3 January and 14:30. Left out if
    it can't be read, so notification_svc uses its own words."""
    moment = _local(start_time)
    if moment is None:
        return {}
    return {"session_date": f"{moment.day} {moment:%B}", "session_time": f"{moment:%H:%M}"}


def day(when):
    """A date such as 3 January, or None if it can't be read."""
    moment = _local(when)
    return None if moment is None else f"{moment.day} {moment:%B}"
