import math
import uuid
from flask_login import UserMixin

from users_svc.Objects.Preferences import LearningTeachingStyles, Time, Location

from .Role import Role
from .UserStatus import UserStatus


def _validate_budget(budget):
    if budget is not None and (
        not isinstance(budget, (int, float))
        or isinstance(budget, bool)
        or budget < 0
        or (isinstance(budget, float) and not math.isfinite(budget))
    ):
        raise ValueError("Budget must be a non-negative finite number or null.")
    return budget


class Preferences:
    def __init__(self, preference_data: dict | None = None):
        if preference_data is None:
            preference_data = {}
        elif not isinstance(preference_data, dict):
            raise ValueError("Preference data must be a dictionary.")

        styles = preference_data.get("styles", {})
        if not isinstance(styles, dict):
            raise ValueError("Preference styles must be a dictionary of scores.")

        self.styles = {style: 0 for style in LearningTeachingStyles}
        for key, score in styles.items():
            try:
                style = LearningTeachingStyles(key)
            except (ValueError, TypeError):
                raise ValueError(f"Unknown preference style: {key!r}.") from None
            if type(score) is not int or not 0 <= score <= 10:
                raise ValueError("Preference scores must be integers from 0 to 10.")
            self.styles[style] = score

        self.availability = Time(preference_data.get("availability", Time.FLEXIBLE))
        self.location = Location(preference_data.get("location", Location.FLEXIBLE))
        self.budget = _validate_budget(preference_data.get("budget"))

    def to_dict(self):
        return {
            "styles": {style.value: score for style, score in self.styles.items()},
            "availability": self.availability.value,
            "location": self.location.value,
            "budget": self.budget,
        }
class User(UserMixin):
    def __init__(self, username, passhash, email, college_id=None, user_id=None,
                 status=UserStatus.ACTIVE, roles=None, learning_preferences=None,
                 learning_preferences_completed=False,
                 teaching_preferences=None, teaching_preferences_completed=False,
                username_completed=True, email_verified=True, tutor_removed=False):
        """Build a user with UUID identifiers and enum values, defaulting to an active
        student.

        Args:
            username (str): Username used to identify the account.
            passhash (str): Previously generated password hash.
            email (str): Email address used to identify the account.
            college_id (str | uuid.UUID | None): Associated college identifier.
                Defaults to None.
            user_id (str | uuid.UUID | None): User identifier. Defaults to a newly
                generated UUID.
            status (UserStatus | str): Initial account status. Defaults to active.
            roles (list[Role | str] | None): User roles. Defaults to the student
                role.
            learning_preferences (dict | None): Mapping with "styles" (a mapping of
                LearningTeachingStyles enum or lowercase string keys to scores from
                0 to 10), "availability" (a Time enum or string value), and "location"
                (a Location enum or string value), and optional "budget" (a
                non-negative finite number or None). Missing styles default to zero,
                availability and location to flexible, and budget to None.
            email_verified (bool): Whether email ownership is verified. Defaults
                to True for compatibility with existing accounts.
            learning_preferences_completed (bool): Whether learning preference onboarding is complete.
            username_completed (bool): Whether the user has chosen their username.
            teaching_preferences (dict | None): Same shape as learning_preferences,
                describing the user's teaching preferences.
            teaching_preferences_completed (bool): Whether the user has set their
                teaching preferences, so unset differs from all-zero scores.
            tutor_removed (bool): Whether a platform admin removed tutor status, so
                module approvals must not grant it again.

        Raises:
            ValueError: An identifier or enum value is invalid.
        """
        self.id = uuid.UUID(str(user_id)) if user_id else uuid.uuid4()
        self.username = username
        self.passhash = passhash
        self.email = email
        self.college = uuid.UUID(str(college_id)) if college_id else None
        self.status = UserStatus(status)
        self.roles = [Role(role) for role in roles] if roles is not None else [Role.STUDENT]
        self.preferences = {
            "learning": Preferences(learning_preferences),
            "teaching": Preferences(teaching_preferences),
        }
        self.email_verified = email_verified
        self.learning_preferences_completed = learning_preferences_completed
        self.teaching_preferences_completed = teaching_preferences_completed
        self.username_completed = username_completed
        self.tutor_removed = tutor_removed

    def set_availability(self, type, availability):
        """
        Args:
            type (str): Either "learning" or "teaching".
            availability (Time | str): The availability to set.

        Returns:
            Time: The updated availability.

        Raises:
            ValueError: If the preference type or availability is invalid.
        """
        if type not in ["learning", "teaching"]:
            raise ValueError("Invalid preference type.")
        if not isinstance(availability, (Time, str)):
            raise ValueError("Availability must be a Time enum or string value.")
        self.preferences[type].availability = Time(availability) if isinstance(availability, str) else availability
        return self.preferences[type].availability

    def set_location(self, type, location):
        """
        Set the location for the specified preference type.

        Args:
            type (str): Either "learning" or "teaching".
            location (Location | str): The location to set.

        Returns:
            Location: The updated location.

        Raises:
            ValueError: If the preference type or location is invalid.
        """
        if type not in ["learning", "teaching"]:
            raise ValueError("Invalid preference type.")
        if not isinstance(location, (Location, str)):
            raise ValueError("Location must be a Location enum or string value.")
        self.preferences[type].location = Location(location) if isinstance(location, str) else location
        return self.preferences[type].location      

    def set_budget(self, type, budget):
        """
        Set the budget for the specified preference type.

        Args:
            type (str): Either "learning" or "teaching".
            budget (float | None): The budget to set.

        Returns:
            float | None: The updated budget.

        Raises:
            ValueError: If the preference type is invalid or the budget is not a
                non-negative finite number or None.
        """
        if type not in ["learning", "teaching"]:
            raise ValueError("Invalid preference type.")
        self.preferences[type].budget = _validate_budget(budget)
        return self.preferences[type].budget

    def set_learning_preference_styles(self, preferences):
        """Update supplied learning preference scores, preserving unspecified preferences.

        Accept LearningTeachingStyles members or their lowercase string values as keys.
        Raise ValueError for unknown keys or scores outside the integer range 0–10,
        leaving all scores unchanged if validation fails.
        """
        if not isinstance(preferences, dict):
            raise ValueError("Preferences must be a dictionary of scores.")
        updates = {}
        for key, score in preferences.items():
            try:
                preference = LearningTeachingStyles(key)
            except (ValueError, TypeError):
                raise ValueError(f"Unknown learning preference: {key!r}.") from None
            if type(score) is not int or not 0 <= score <= 10:
                raise ValueError("Preference scores must be integers from 0 to 10.")
            updates[preference] = score
        self.preferences["learning"].styles.update(updates)

    def set_teaching_preference_styles(self, preferences):
        """Update supplied teaching preference scores, preserving unspecified preferences.

        Accept LearningTeachingStyles members or their lowercase string values as keys.
        Raise ValueError for unknown keys or scores outside the integer range 0–10,
        leaving all scores unchanged if validation fails.
        """
        if not isinstance(preferences, dict):
            raise ValueError("Preferences must be a dictionary of scores.")
        updates = {}
        for key, score in preferences.items():
            try:
                preference = LearningTeachingStyles(key)
            except (ValueError, TypeError):
                raise ValueError(f"Unknown teaching preference: {key!r}.") from None
            if type(score) is not int or not 0 <= score <= 10:
                raise ValueError("Preference scores must be integers from 0 to 10.")
            updates[preference] = score
        self.preferences["teaching"].styles.update(updates)


    @property
    def is_active(self):
        """Return whether the account is active and its email is verified.

        Returns:
            bool: True for an active account with a verified email.
        """
        return self.status == UserStatus.ACTIVE and self.email_verified

    def to_profile_dict(self):
        """Return general details safe to show other users; excludes email and status.

        Returns:
            dict: JSON-compatible profile for display to other users.
        """
        return {
            "id": str(self.id), "username": self.username,
            "college_id": str(self.college) if self.college else None,
            "roles": [role.value for role in self.roles],
            "preferences": {
                "learning": self.preferences["learning"].to_dict(),
                "teaching": self.preferences["teaching"].to_dict(),
            },
            "learning_preferences_completed": self.learning_preferences_completed,
            "teaching_preferences_completed": self.teaching_preferences_completed,
        }

    def to_public_dict(self):
        """Return JSON-compatible user details without the password hash.

        Returns:
            dict: JSON-compatible user details excluding the password hash.
        """
        return {
            "id": str(self.id), "username": self.username, "email": self.email,
            "college_id": str(self.college) if self.college else None,
            "status": self.status.value, "roles": [role.value for role in self.roles],
            "email_verified": self.email_verified,
            "preferences": {
                "learning": self.preferences["learning"].to_dict(),
                "teaching": self.preferences["teaching"].to_dict(),
            },  
            "learning_preferences_completed": self.learning_preferences_completed,
            "teaching_preferences_completed": self.teaching_preferences_completed,
            "username_completed": self.username_completed,
            "tutor_removed": self.tutor_removed,
        }
