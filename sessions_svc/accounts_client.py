"""Asks the users service whether an account may take part in a new session (YGPT-116)."""
from urllib.parse import quote

import requests


class AccountsUnavailable(Exception):
    """The users service is not configured or could not answer."""


def get_restrictions(config, user_id):
    """Return {suspended, tutorRemoved} for an account, or None if it does not exist.

    suspended is true for banned accounts too. Raises AccountsUnavailable if the
    users service cannot say.
    """
    url, token = config.get("USERS_API_URL"), config.get("COLLEGE_SYNC_TOKEN")
    if not url or not token:
        raise AccountsUnavailable("Users service is not configured")
    try:
        response = requests.get(
            f"{url.rstrip('/')}/internal/users/{quote(str(user_id), safe='')}/restrictions",
            headers={"X-College-Sync-Token": token}, timeout=2,
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        data = response.json()
        return {"suspended": data["suspended"], "tutorRemoved": data["tutor_removed"]}
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        raise AccountsUnavailable(type(error).__name__) from None
