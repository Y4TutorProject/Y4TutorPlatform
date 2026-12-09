"""Promote accounts using module memberships owned by the LMS service."""
import json
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from .college_client import NoRedirect
from .Objects.Role import Role

# How long to wait before asking the LMS about the same account again.
RECHECK_SECONDS = 300


class ModuleRolesClient:
    def __init__(self, base_url, token, recheck_seconds=RECHECK_SECONDS, clock=time.monotonic):
        self.base_url = base_url.rstrip('/')
        self.token = token
        self.opener = build_opener(NoRedirect())
        self.recheck_seconds = recheck_seconds
        self.clock = clock
        self._checked = {}
        self._lock = threading.Lock()

    def _due(self, user_id):
        """Claim the next lookup for an account, or return False if it was checked recently.

        A dashboard load makes several services ask /users/me at once, and the LMS
        is one of them. Asking the LMS on each of those requests filled its workers
        with requests waiting on this service, so every request timed out.
        """
        now = self.clock()
        with self._lock:
            last = self._checked.get(user_id)
            if last is not None and now - last < self.recheck_seconds:
                return False
            self._checked[user_id] = now
            if len(self._checked) > 10000:
                self._checked = {key: at for key, at in self._checked.items()
                                 if now - at < self.recheck_seconds}
            return True

    def has_tutor_module(self, user):
        if not self.token or not user.college or not self._due(str(user.id)):
            return False
        request = Request(
            f'{self.base_url}/internal/college/{user.college}/users/{user.id}/module-roles',
            headers={'X-College-Sync-Token': self.token})
        try:
            with self.opener.open(request, timeout=5) as response:
                return json.load(response).get('tutor') is True
        except (HTTPError, URLError, OSError, ValueError, AttributeError):
            # A failed lookup must never grant a role or prevent student access.
            return False


def synchronize_tutor_role(app, user):
    if user and user.is_active and Role.TUTOR not in user.roles and not user.tutor_removed:
        if app.extensions['module_roles_client'].has_tutor_module(user):
            app.extensions['users_dao'].grant_tutor_role(user)
            user.roles.append(Role.TUTOR)
    return user
