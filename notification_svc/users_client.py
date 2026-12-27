""" connection to user service for notification email lookup """
from urllib.parse import quote

import requests


class UserLookupError(Exception):
    """The notification recipient's email could not be resolved."""


def lookup_notification_email(base_url, token, recipient_id):
    if not base_url or not token:
        raise UserLookupError("User lookup is not configured.")
    if not isinstance(recipient_id, str) or not recipient_id.strip():
        raise ValueError("recipient_id is required.")
    url = f"{base_url.rstrip('/')}/internal/users/{quote(recipient_id, safe='')}/notification-email"
    try:
        response = requests.get(
            url,
            headers={"X-Notification-User-Lookup-Token": token},
            timeout=5,
            allow_redirects=False,
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise UserLookupError("User lookup returned an unexpected status.")
        data = response.json()
    except (requests.RequestException, ValueError) as error:
        raise UserLookupError("User lookup failed.") from error
    email = data.get("email") if isinstance(data, dict) else None
    if not isinstance(email, str) or not email.strip():
        raise UserLookupError("User lookup returned an invalid email.")
    return email
