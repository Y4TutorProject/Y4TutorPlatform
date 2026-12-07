import json
from http.cookies import SimpleCookie
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener


class AuthenticationError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def admin_college(user):
    """The college an admin is limited to, or None for platform admins, who see every college.

    A college admin's college_id is only set once the college service has
    confirmed they own that college, so it can be used here. Raises
    AuthenticationError with 403 for anyone else.
    """
    roles = user.get("roles") or []
    if "platform_admin" in roles:
        return None
    if "college_admin" in roles and user.get("college_id"):
        return user["college_id"]
    raise AuthenticationError("Administrator access required.", 403)


class NoRedirect(HTTPRedirectHandler):
    """Never follow redirects, so the session cookie is not sent anywhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class UsersAuthClient:
    """Checks the browser's users session, the same way college_svc does."""

    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")
        self.opener = build_opener(NoRedirect())

    def _request(self, method, path, session_cookie, user_agent, csrf_token=None):
        """Send a request to the users API with the browser's session. Returns (status, body)."""
        cookie = SimpleCookie()
        cookie["tutor_session"] = session_cookie
        headers = {"Cookie": cookie.output(header="").strip(), "User-Agent": user_agent}
        if csrf_token:
            headers["X-CSRFToken"] = csrf_token
        if method == "POST":
            headers["Content-Type"] = "application/json"
        request = Request(self.base_url + path, headers=headers, method=method,
                          data=b"{}" if method == "POST" else None)
        try:
            with self.opener.open(request, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            try:
                return error.code, json.load(error)
            except ValueError:
                return error.code, {}
            finally:
                error.close()
        except (URLError, OSError, ValueError):
            raise AuthenticationError("Authentication service temporarily unavailable.", 503) from None

    def _user(self, status, body):
        if status == 401:
            raise AuthenticationError("Authentication required.", 401)
        if status == 400:
            raise AuthenticationError("Missing, invalid, or expired CSRF token.", 400)
        if status != 200:
            raise AuthenticationError("Authentication service temporarily unavailable.", 503)
        user = body.get("user")
        if not isinstance(user, dict) or not user.get("email_verified"):
            raise AuthenticationError("Authentication required.", 401)
        return user

    def authenticate(self, session_cookie, user_agent):
        """Return the signed-in user for a read request.

        Raises AuthenticationError with 401 for no or an invalid session, or 503
        if the users API cannot be reached.
        """
        if not session_cookie:
            raise AuthenticationError("Authentication required.", 401)
        return self._user(*self._request("GET", "/users/me", session_cookie, user_agent))

    def verify(self, session_cookie, user_agent, csrf_token):
        """Return the signed-in user for a write, after the users API checks the CSRF token.

        Raises AuthenticationError with 400 for a bad CSRF token, as well as the
        errors from authenticate.
        """
        self.authenticate(session_cookie, user_agent)
        return self._user(*self._request("POST", "/auth/verify", session_cookie, user_agent, csrf_token))

    def check_can_moderate(self, session_cookie, user_agent, user_id):
        """Ask the users API whether the signed-in admin may act against an account.

        The rules are the same as for suspending. Returns (status, body).
        """
        return self._request("GET", f"/users/{quote(str(user_id), safe='')}/can-moderate", session_cookie, user_agent)

    def list_restricted(self, session_cookie, user_agent):
        """Ask the users API for the restricted accounts the signed-in admin can see. Returns (status, body)."""
        return self._request("GET", "/users/restricted", session_cookie, user_agent)

    def change_account(self, session_cookie, user_agent, csrf_token, user_id, change):
        """Ask the users API to change an account as the signed-in admin.

        change is suspend, ban, reinstate, remove-tutor or restore-tutor. The
        users API decides whether this admin may do it. Returns (status, body).
        """
        return self._request("POST", f"/users/{quote(str(user_id), safe='')}/{change}", session_cookie, user_agent, csrf_token)
