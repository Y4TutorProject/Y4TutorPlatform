import json
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.request import Request

from flask import Blueprint, abort, current_app, g, redirect, render_template

from users_client import login_required, open_upstream, upstream_request
from .account import is_platform_admin

bp = Blueprint("platform", __name__)

# Services shown in the service status list, by display name and config key.
SERVICES = (
    ("Users", "USERS_API_URL"),
    ("College", "COLLEGE_API_URL"),
    ("LMS", "LMS_API_URL"),
    ("Messaging", "MESSAGING_API_URL"),
    ("Matching", "MATCHING_API_URL"),
    ("Sessions", "SESSIONS_API_URL"),
)


class SignedOut(Exception):
    """The users session ended while loading the platform dashboard."""


def fetch(base_url_key, path, field):
    """Return one field of an upstream JSON response, or None if the service fails."""
    try:
        with open_upstream(upstream_request(base_url_key, path)) as response:
            return json.load(response).get(field)
    except HTTPError as error:
        error.close()
        if error.code == 401:
            raise SignedOut() from None
        current_app.logger.warning("Platform dashboard lookup %s failed with HTTP %s", path, error.code)
    except (URLError, OSError, ValueError) as error:
        current_app.logger.warning("Platform dashboard lookup %s failed (%s)", path, type(error).__name__)
    return None


def service_reachable(opener, base_url):
    """Return True if the service answers at all, even with an error status."""
    if not base_url:
        return False
    try:
        with opener.open(Request(base_url.rstrip("/") + "/health"), timeout=2):
            return True
    except HTTPError as error:
        error.close()
        return True
    except (URLError, OSError, ValueError):
        return False


def service_status():
    """Check every service at once so one slow service does not add up."""
    opener = current_app.extensions["users_opener"]
    urls = [current_app.config.get(key) for _, key in SERVICES]
    with ThreadPoolExecutor(max_workers=len(urls)) as pool:
        reachable = list(pool.map(lambda url: service_reachable(opener, url), urls))
    return [{"name": name, "reachable": up} for (name, _), up in zip(SERVICES, reachable)]


def college_cards(colleges, summary):
    """Join each college with its account counts from the users service."""
    counts = (summary or {}).get("colleges") or {}
    empty = {"total": 0, "students": 0, "tutors": 0, "admins": 0}
    return [{**college, "accounts": counts.get(college.get("id"), empty)} for college in colleges or []]


@bp.get("/platform-dashboard")
@login_required
def platform_dashboard():
    if not is_platform_admin(g.user):
        abort(403)
    try:
        summary = fetch("USERS_API_URL", "/platform/summary", "summary")
        admins = fetch("USERS_API_URL", "/platform/admins", "admins")
        colleges = fetch("COLLEGE_API_URL", "/platform/colleges", "colleges")
    except SignedOut:
        return redirect("/login")

    college_statuses = {}
    for college in colleges or []:
        college_statuses[college.get("status")] = college_statuses.get(college.get("status"), 0) + 1

    return render_template(
        "platform_dashboard.html",
        user=g.user,
        summary=summary,
        admins=admins,
        colleges=college_cards(colleges, summary),
        colleges_loaded=colleges is not None,
        college_statuses=college_statuses,
        services=service_status(),
    )
