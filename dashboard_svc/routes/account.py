import json
import logging
from urllib.error import HTTPError, URLError

from flask import Blueprint, abort, flash, g, redirect, render_template, request

from users_client import login_required, users_api_json_request
from .tutor import needs_teaching_preferences

bp = Blueprint("account", __name__)
logger = logging.getLogger(__name__)

PREFERENCE_STYLES = ("visual", "auditory", "reading_writing", "kinesthetic")
PREFERENCE_AVAILABILITIES = {"morning", "afternoon", "evening"}
PREFERENCE_LOCATIONS = {"in_person", "online"}


def can_manage_college(user):
    return "college_admin" in (user.get("roles") or []) and bool(user.get("college_id"))


def is_platform_admin(user):
    return "platform_admin" in (user.get("roles") or [])


@bp.get("/account")
@login_required
def account():
    return render_template(
        "account.html",
        user=g.user,
        can_manage_college=can_manage_college(g.user),
    )


@bp.get("/preferences")
@login_required
def preferences():
    kind = request.args.get("type", "learning")
    if kind not in {"learning", "teaching"}:
        abort(404)
    return _render_preferences(kind)


@bp.post("/preferences")
@login_required
def save_preferences():
    """Validate the submitted preference form and save its ratings upstream."""
    kind = request.args.get("type", "learning")
    if kind not in {"learning", "teaching"}:
        abort(404)
    logger.info("Saving %s preferences for user %s", kind, g.user.get("id"))
    preference_data = _preference_bundle(g.user, kind)
    try:
        scores = {
            style: int(request.form[style])
            for style in PREFERENCE_STYLES
        }
    except (KeyError, ValueError):
        return _render_preferences(
            kind, error="Provide a score for each of the four preferences."
        ), 400
    if any(score < 0 or score > 10 for score in scores.values()):
        return _render_preferences(
            kind, scores=scores, error="Preference scores must be from 0 to 10."
        ), 400

    availability = request.form.get(
        "availability", preference_data.get("availability", "morning"),
    )
    location = request.form.get(
        "location", preference_data.get("location", "online"),
    )
    if availability not in PREFERENCE_AVAILABILITIES:
        return _render_preferences(
            kind, scores=scores, availability=availability, location=location,
            error="Select a valid availability.",
        ), 400
    if location not in PREFERENCE_LOCATIONS:
        return _render_preferences(
            kind, scores=scores, availability=availability, location=location,
            error="Select a valid location.",
        ), 400

    onboarding = _preference_onboarding(kind, g.user)
    saved_scores = preference_data.get("styles", preference_data)
    if not isinstance(saved_scores, dict):
        saved_scores = {}
    saved_scores = {
        style: saved_scores.get(style, 0)
        for style in PREFERENCE_STYLES
    }
    updates = []
    if onboarding or scores != saved_scores:
        updates.append((
            f"/users/me/preferences/styles/{kind}",
            {"preferences": scores},
        ))
    if onboarding or availability != preference_data.get("availability", "morning"):
        updates.append((
            f"/users/me/preferences/availability/{kind}",
            {"availability": availability},
        ))
    if onboarding or location != preference_data.get("location", "online"):
        updates.append((
            f"/users/me/preferences/location/{kind}",
            {"location": location},
        ))

    try:
        for path, payload in updates:
            with users_api_json_request(path, payload) as response:
                result = json.load(response)
                status = response.status
            if status >= 400 or not isinstance(result, dict) or not isinstance(result.get("user"), dict):
                raise ValueError("Users service returned an invalid response.")
    except HTTPError as error:
        try:
            error_response = json.loads(error.read())
        except (json.JSONDecodeError, UnicodeDecodeError):
            error_response = {}
        message = (
            error_response.get("error", "Unable to save preferences.")
            if isinstance(error_response, dict) else "Unable to save preferences."
        )
        if error.code == 401:
            return redirect("/login")
        return _render_preferences(
            kind, scores=scores, availability=availability, location=location,
            error=message,
        ), error.code
    except (URLError, OSError, ValueError) as error:
        logger.warning("Preference update failed (%s)", type(error).__name__)
        return _render_preferences(
            kind, scores=scores, availability=availability, location=location,
            error="Users service is temporarily unavailable. Please try again.",
        ), 503

    if onboarding:
        if "college_admin" in (g.user.get("roles") or []) and not g.user.get("college_id"):
            return redirect("/register-college")
        return redirect("/dashboard")

    flash(f"Your {kind} preferences have been saved.", "success")
    return redirect(f"/preferences?type={kind}")


def _preference_bundle(user, kind):
    preference_sets = user.get("preferences")
    if isinstance(preference_sets, dict):
        preference_data = preference_sets.get(kind)
        if isinstance(preference_data, dict):
            return preference_data
        if kind == "learning" and "learning" not in preference_sets:
            return preference_sets
    if kind == "teaching":
        teaching_preferences = user.get("teaching_preferences")
        if isinstance(teaching_preferences, dict):
            return teaching_preferences
    return {}


def _render_preferences(kind, scores=None, availability=None, location=None, error=None):
    user = g.user
    preference_data = _preference_bundle(user, kind)
    saved_scores = preference_data.get("styles", {}) if isinstance(preference_data, dict) else {}
    if isinstance(preference_data, dict) and "styles" not in preference_data:
        saved_scores = preference_data
    if scores is None:
        scores = saved_scores
    if availability is None:
        availability = preference_data.get("availability", "morning")
    if location is None:
        location = preference_data.get("location", "online")

    onboarding = _preference_onboarding(kind, user)
    return render_template(
        "preferences.html",
        user=user,
        kind=kind,
        scores=scores,
        availability=availability,
        location=location,
        onboarding=onboarding,
        error=error,
        can_manage_college=can_manage_college(user),
    )


def _preference_onboarding(kind, user):
    if kind == "learning":
        return user.get(
            "learning_preferences_completed", user.get("preferences_completed"),
        ) is False
    return needs_teaching_preferences(user)
