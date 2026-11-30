import json
import logging
from urllib.error import HTTPError, URLError

from flask import Blueprint, abort, flash, g, redirect, render_template, request

from users_client import login_required, users_api_json_request
from .tutor import needs_teaching_preferences

bp = Blueprint("account", __name__)
logger = logging.getLogger(__name__)

PREFERENCE_STYLES = ("visual", "auditory", "reading_writing", "kinesthetic")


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

    onboarding = _preference_onboarding(kind, g.user)
    path = f"/users/me/preferences/styles/{kind}"
    try:
        with users_api_json_request(path, {"preferences": scores}) as response:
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
        return _render_preferences(kind, scores=scores, error=message), error.code
    except (URLError, OSError, ValueError) as error:
        logger.warning("Preference update failed (%s)", type(error).__name__)
        return _render_preferences(
            kind, scores=scores,
            error="Users service is temporarily unavailable. Please try again.",
        ), 503

    if onboarding:
        if "college_admin" in (g.user.get("roles") or []) and not g.user.get("college_id"):
            return redirect("/register-college")
        return redirect("/dashboard")

    flash(f"Your {kind} preferences have been saved.", "success")
    return redirect(f"/preferences?type={kind}")


def _render_preferences(kind, scores=None, error=None):
    user = g.user
    preference_sets = user.get("preferences")
    if isinstance(preference_sets, dict) and kind in preference_sets:
        preference_data = preference_sets[kind]
    elif kind == "learning":
        preference_data = preference_sets
    else:
        preference_data = user.get("teaching_preferences")
    saved_scores = preference_data.get("styles", {}) if isinstance(preference_data, dict) else {}
    if isinstance(preference_data, dict) and "styles" not in preference_data:
        saved_scores = preference_data
    if scores is None:
        scores = saved_scores

    onboarding = _preference_onboarding(kind, user)
    return render_template(
        "preferences.html",
        user=user,
        kind=kind,
        scores=scores,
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
