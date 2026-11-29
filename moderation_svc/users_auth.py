import json
from http.cookies import SimpleCookie
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class AuthenticationError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    """Never follow redirects, so the session cookie is not sent anywhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class UsersAuthClient:
    """Checks the browser's users session, the same way college_svc does."""

    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")
        self.opener = build_opener(NoRedirect())

    def authenticate(self, session_cookie, user_agent):
        """Return the signed-in user from the users API.

        Raises AuthenticationError with 401 for no or an invalid session, or 503
        if the users API cannot be reached.
        """
        if not session_cookie:
            raise AuthenticationError("Authentication required.", 401)
        cookie = SimpleCookie()
        cookie["tutor_session"] = session_cookie
        request = Request(self.base_url + "/users/me", headers={
            "Cookie": cookie.output(header="").strip(), "User-Agent": user_agent,
        })
        try:
            with self.opener.open(request, timeout=5) as response:
                user = json.load(response).get("user")
        except HTTPError as error:
            error.close()
            if error.code == 401:
                raise AuthenticationError("Authentication required.", 401) from None
            raise AuthenticationError("Authentication service temporarily unavailable.", 503) from None
        except (URLError, OSError, ValueError):
            raise AuthenticationError("Authentication service temporarily unavailable.", 503) from None
        if not isinstance(user, dict) or not user.get("email_verified"):
            raise AuthenticationError("Authentication required.", 401)
        return user
