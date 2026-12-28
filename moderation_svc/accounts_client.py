"""Puts an account under review after a chargeback (YGPT-147), with the users service's service token."""
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


class AccountsUnavailable(Exception):
    """The users service is not configured or did not answer."""


class AccountsClient:
    def __init__(self, url, token):
        self.url = url
        self.token = token

    def put_under_review(self, user_id):
        """Suspend the account until an admin decides. Safe to repeat, and leaves a ban as it is."""
        if not self.url or not self.token:
            raise AccountsUnavailable("Users service is not configured")
        request = Request(f"{self.url.rstrip('/')}/internal/users/{quote(str(user_id), safe='')}/review", data=b"",
                          method="POST", headers={"X-College-Sync-Token": self.token})
        try:
            with urlopen(request, timeout=10) as response:
                response.read()
        except (URLError, OSError) as error:
            raise AccountsUnavailable(str(error)) from None
