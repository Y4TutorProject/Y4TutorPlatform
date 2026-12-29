from flask import current_app, json, render_template
from urllib.parse import quote
from urllib.error import URLError
import requests
from clean_text import clean_deep
from users_client import login_required, open_upstream, upstream_request




def render_tutor_dashboard(user, can_manage_college):
    modules = get_modules_for_tutor(user["id"])
    current_app.logger.info("Rendering tutor dashboard for user: %s. [modules: %s]", user["id"], modules)
    return render_template(
        "tutor_dashboard.html",
        role="tutor",
        user=user,
        can_manage_college=can_manage_college,
        is_student=False,
        modules=modules,
    )

def get_modules_for_tutor(tutor_id):
    try:
        with open_upstream(upstream_request("LMS_API_URL", "/tutors/me/modules")) as response:
            result = clean_deep(json.load(response))
            if not isinstance(result, dict) or not isinstance(result.get("modules"), list):
                raise ValueError("Invalid tutor module list")
            if any(not isinstance(module, dict) or not isinstance(module.get("id"), str)
                   or not isinstance(module.get("display_name"), str)
                   for module in result["modules"]):
                raise ValueError("Invalid tutor module details")
            modules = [
                {"module_id": module["id"], "module_name": module["display_name"]}
                for module in result["modules"]
            ]
    except (URLError, OSError, requests.RequestException, ValueError):
        current_app.logger.warning("Failed to get modules for tutor: %s", tutor_id)
        modules = []
    return modules


def is_tutor(user):
    """Return whether the users service lists the tutor role for this user."""
    return "tutor" in (user.get("roles") or [])


def needs_teaching_preferences(user):
    """Return whether an approved tutor still has to set their teaching preferences."""
    return user.get("teaching_preferences_completed") is not True and is_tutor(user)
