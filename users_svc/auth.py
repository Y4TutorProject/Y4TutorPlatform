from multiprocessing import AuthenticationError

from flask import Blueprint, current_app, jsonify, request, session
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf.csrf import generate_csrf
from .Objects.Role import Role
from .Objects.Preferences import LearningTeachingStyles
from .Objects.UserStatus import UserStatus
import uuid
from pymongo.errors import DuplicateKeyError
from .credentials import normalize_username
from .module_roles import synchronize_tutor_role
import logging

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.WARNING)


auth = Blueprint("auth", __name__)

def current_role():
    """Get the current active role for the authenticated user.

    Returns:
        Role | None: The current active role for the authenticated user, or None if no role is selected or available.
    """
    ROLE_PRIORITY = [Role.PLATFORM_ADMIN, Role.COLLEGE_ADMIN, Role.TUTOR, Role.STUDENT]
    roles = [role.value for role in current_user.roles]
    try:
        selected = Role(session.get("active_role"))
    except ValueError:
        selected = None
    if selected and selected.value in roles:
        return selected
    for role in ROLE_PRIORITY:
        if role.value in roles:
            return role
    return next((role for role in ROLE_PRIORITY if role.value in roles), None)

def json_body():
    """Parse the request body as a JSON object.

    Returns:
        dict: Parsed JSON object from the request body.

    Raises:
        ValueError: The request body is not a JSON object.
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError("A JSON object is required.")
    return data


@auth.get("/auth/csrf")
def csrf_token():
    """Return a CSRF token tied to the current users session.

    Returns:
        Response: JSON response containing the session-bound CSRF token.
    """
    return jsonify(csrf_token=generate_csrf())


@auth.post("/auth/login")
def login():
    """Authenticate credentials, start a fresh session, and return user details and
    a CSRF token.

    Returns:
        Response | tuple[Response, int]: Public user details and a fresh CSRF
            token, or a JSON error response.
    """
    try:
        data = json_body()
    except ValueError as error:
        return jsonify(error=str(error)), 400
    try:
        user = current_app.extensions["users_service"].log_in(
            data.get("email"), data.get("password"),
        )
    except ValueError:
        user = None
    logger.warning("Attempted login for email: %s", data.get("email"))
    if user is None:
        return jsonify(error="Invalid email or password."), 401
    session.clear()
    synchronize_tutor_role(current_app, user)
    login_user(user, remember=False)
    session.permanent = True
    return jsonify(user=user.to_public_dict(), csrf_token=generate_csrf(), active_role=current_role().value if current_role() else None)


@auth.post("/auth/logout")
@login_required
def logout():
    """End the authenticated session and return a CSRF token for the cleared
    session.

    Returns:
        Response: Logout confirmation and a CSRF token for the cleared session.
    """
    logout_user()
    session.clear()
    return jsonify(message="Logged out.", csrf_token=generate_csrf())


@auth.get("/users/me")
@login_required
def me():
    """Return public details for the authenticated user.

    Returns:
        Response: JSON response containing public details for the signed-in
            user.
    """
    return jsonify(user=current_user.to_public_dict())


@auth.get("/users/<user_id>")
@login_required
def get_user_profile(user_id):
    """Return general profile details for another active user in the caller's college.

    Returns:
        Response | tuple[Response, int]: JSON profile, or 404 when the user does
            not exist, is inactive, or belongs to a different college.
    """
    user = current_app.extensions["users_dao"].get_user(user_id)
    if (user is None or not user.is_active or current_user.college is None
            or user.college != current_user.college):
        return jsonify(error="User not found."), 404
    return jsonify(user=user.to_profile_dict())


@auth.post("/auth/verify")
@login_required
def verify():
    # CSRFProtect validates POSTs before this session check runs.
    """Confirm the authenticated session after CSRF validation for other services.

    Returns:
        Response: JSON response confirming the authenticated user after CSRF
            validation.
    """
    return jsonify(user=current_user.to_public_dict())


@auth.get("/college/<college_id>/users")
@login_required
def college_users(college_id):
    if Role.COLLEGE_ADMIN not in current_user.roles or str(current_user.college) != college_id:
        return jsonify(error="College administrator access required."), 403
    college = current_app.extensions["college_client"].get_college(college_id)
    if not college or college.get('admin_id') != str(current_user.id):
        return jsonify(error="College not found or not owned by this administrator."), 403
    return jsonify(users=current_app.extensions['users_dao'].list_college_users(college_id))

def platform_admin_only():
    """Return a 403 response unless the signed-in account is a platform admin."""
    if Role.PLATFORM_ADMIN not in current_user.roles:
        return jsonify(error="Platform administrator access required."), 403
    return None


@auth.get("/platform/summary")
@login_required
def platform_summary():
    """Return account counts for the platform dashboard.

    Returns:
        Response | tuple[Response, int]: Platform-wide and per-college account
            counts, or 403 for accounts without the platform admin role.
    """
    return platform_admin_only() or jsonify(summary=current_app.extensions["users_dao"].platform_summary())


@auth.get("/platform/admins")
@login_required
def list_platform_admins():
    """Return every platform admin account.

    Returns:
        Response | tuple[Response, int]: Platform admins, or 403 for accounts
            without the platform admin role.
    """
    return platform_admin_only() or jsonify(admins=current_app.extensions["users_dao"].list_platform_admins())


@auth.post("/platform/admins")
@login_required
def create_platform_admin():
    """Create a new platform admin account from the platform dashboard.

    Returns:
        Response | tuple[Response, int]: The new account with status 201, 400 for
            invalid details, 403 for non-platform admins or 409 for a taken
            email or username.
    """
    denied = platform_admin_only()
    if denied:
        return denied
    try:
        data = json_body()
        user = current_app.extensions["users_service"].create_platform_admin(
            data.get("email"), data.get("username"), data.get("password"))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except DuplicateKeyError:
        return jsonify(error="Email or username is already registered."), 409
    return jsonify(admin={key: value for key, value in user.to_public_dict().items()
                          if key in ("id", "username", "email", "status")}), 201


def moderation_target(user_id):
    """Find an account the signed-in admin may act against.

    Platform admins can act against anyone except other platform admins. College
    admins can act against students and tutors in their own college. Nobody can
    act against themselves.

    Returns:
        tuple[User | None, tuple[Response, int] | None]: The account, or the 403
            or 404 response to send instead.
    """
    roles = current_user.roles
    if Role.PLATFORM_ADMIN not in roles and Role.COLLEGE_ADMIN not in roles:
        return None, (jsonify(error="Administrator access required."), 403)
    target = current_app.extensions["users_dao"].get_user(user_id)
    if target is None:
        return None, (jsonify(error="User not found."), 404)
    if target.id == current_user.id:
        return None, (jsonify(error="You cannot take action against your own account."), 403)
    if Role.PLATFORM_ADMIN in target.roles:
        return None, (jsonify(error="You cannot take action against platform administrators here."), 403)
    if Role.PLATFORM_ADMIN not in roles:
        # College admins: only students and tutors in the college they manage.
        if current_user.college is None or target.college != current_user.college:
            return None, (jsonify(error="User not found."), 404)
        if Role.COLLEGE_ADMIN in target.roles:
            return None, (jsonify(error="You cannot take action against college administrators here."), 403)
    return target, None


@auth.get("/users/<user_id>/can-moderate")
@login_required
def can_moderate(user_id):
    """Say whether the signed-in admin may warn or mute an account.

    Returns:
        Response | tuple[Response, int]: The account's ID and username, 403 if not
            allowed, or 404 for an unknown account.
    """
    target, denied = moderation_target(user_id)
    return denied or jsonify(user={"id": str(target.id), "username": target.username})


@auth.post("/users/<user_id>/suspend")
@login_required
def suspend_user(user_id):
    """Suspend an account after a moderation ticket is resolved.

    A suspended account is signed out on its next request.

    Returns:
        Response | tuple[Response, int]: The suspended account's ID and status,
            403 if not allowed, or 404 for an unknown account.
    """
    target, denied = moderation_target(user_id)
    if denied:
        return denied
    user = current_app.extensions["users_service"].change_status(str(target.id), UserStatus.SUSPENDED)
    return jsonify(user={"id": str(user.id), "status": user.status.value})


@auth.post("/users/me/updaterole")
@login_required
def update_role():
    """Update the specified user's role (when the admin approves a student, this will be called).
    only allow updating a student to a tutor.
    only an admin can perform this action.
    Raises a ValueError if the role change is not permitted.
    """
    try:
        if Role.ADMIN.value not in current_user.roles:
            raise ValueError("Admin access required.")
        role = json_body().get("role")
        user = json_body().get("user")
        if Role.STUDENT.value not in user.get("roles", []):
            raise ValueError("Only students can be promoted to tutors.")
        if Role.TUTOR.value in user.get("roles", []):
            raise ValueError("User is already a tutor.")
        user = current_app.extensions["users_service"].update_role(user.id, role)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    if user is None:
        return jsonify(error="User no longer exists."), 404
    return jsonify(user=user.to_public_dict())

@auth.post("/users/me/username")
@login_required
def choose_username():
    """Claim a username for the signed-in account's initial setup."""
    try:
        username = normalize_username(json_body().get("username"))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    if current_user.username_completed:
        if current_user.username == username:
            return jsonify(user=current_user.to_public_dict())
        return jsonify(error="Your username has already been chosen."), 409
    dao = current_app.extensions["users_dao"]
    try:
        updated = dao.set_username(current_user.id, current_user.username, username)
    except DuplicateKeyError:
        return jsonify(error="This username is already taken. Choose another."), 409
    if not updated:
        return jsonify(error="Your username has already been chosen. Refresh the page."), 409
    return jsonify(user=dao.get_user(current_user.id).to_public_dict())

@auth.put("/users/me/preferences/styles/<role>")
@login_required
def set_styles(role):
    return set_preferences(role, "styles", json_body())      

@auth.put("/users/me/preferences/location/<role>") 
@login_required
def set_location(role):
    """
    Set the signed-in user's location preferences for a given role.

    Args:
        role (str): Either "learning" or "teaching".

    Returns:
        Response | tuple[Response, int]: Updated account or an error.
    """
    return set_preferences(role, "location", json_body())

@auth.put("/users/me/preferences/availability/<role>") 
@login_required
def set_availability(role):
    """
    Set the signed-in user's availability preferences for a given role.

    Args:
        role (str): Either "learning" or "teaching".

    Returns:
        Response | tuple[Response, int]: Updated account or an error.   
    """
    return set_preferences(role, "availability", json_body())


def set_preferences(role, element, payload):
    """
    Save the signed-in user's four ratings and complete preference onboarding.

    Args:
        role (str): Either "learning" or "teaching".
        element (str): Either "styles", "location", or "availability".

    Returns:
        Response | tuple[Response, int]: Updated account or an error.

    Raises:
        ValueError: If the preference type is invalid or preferences are incomplete.
    """
    try:
        if not role in ["learning", "teaching"]:
            raise ValueError("Invalid preference type.")
        preferences = payload.get("preferences")
        styles = {pref.value for pref in LearningTeachingStyles}
        location = payload.get("location", None)     
        availability = payload.get("availability", None)
        if element == "styles":
            if not isinstance(preferences, dict) or set(preferences) != styles:
                raise ValueError("Provide a score for each of the four preferences.")
            if role == "learning":
                user = current_app.extensions["users_service"].set_learning_preferences(
                    current_user.id, preferences,
                )
            else:
                user = current_app.extensions["users_service"].set_teaching_preferences(
                    current_user.id, preferences,
                )
        elif element == "location":
            if not isinstance(location, str) or not location:
                raise ValueError("Location must be a non-empty string.")
            user = current_app.extensions["users_service"].set_location(
                current_user.id, role, location
            )
        elif element == "availability":
            if not isinstance(availability, str) or not availability:
                raise ValueError("Availability must be a non-empty string.")
            user = current_app.extensions["users_service"].set_availability(
                current_user.id, role, availability
            )
        else:
            raise ValueError("Invalid preference element.")
    except ValueError as error:
        return jsonify(message=f"Error updating {role} {element} preferences", error=str(error)), 400
    if user is None:
        return jsonify(error="User no longer exists."), 404
    return jsonify(user=user.to_public_dict())

@auth.post("/users/me/college")
@login_required
def assign_college():
    """Complete onboarding by attaching a college owned by the signed-in admin.

    Returns:
        Response | tuple[Response, int]: Updated account or an ownership error.
    """
    if Role.COLLEGE_ADMIN not in current_user.roles:
        return jsonify(error="College administrator access required."), 403
    try:
        data = json_body()
        college_id = str(uuid.UUID(data.get("college_id")))
    except (ValueError, TypeError, AttributeError):
        return jsonify(error="A valid college ID is required."), 400
    college = current_app.extensions["college_client"].get_college(college_id)
    if college is None or college.get("admin_id") != str(current_user.id):
        return jsonify(error="This college does not belong to your account."), 403
    dao = current_app.extensions["users_dao"]
    if not dao.assign_college(str(current_user.id), college_id):
        return jsonify(error="Your account already belongs to another college."), 409
    return jsonify(user=dao.get_user(str(current_user.id)).to_public_dict())
