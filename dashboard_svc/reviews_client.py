"""Ratings from reviews_svc, for the pages that show them (YGPT-88)."""
import requests
from flask import current_app

try:
    from .sessions_client import reviews_request
except ImportError:
    from sessions_client import reviews_request


def rating_summaries(user_ids, role):
    """{user ID: {"count", "average"}} for people as a "tutor" or "student".

    Returns None if reviews_svc can't answer, so pages leave ratings out rather than show
    everyone as having no reviews.
    """
    user_ids = list(dict.fromkeys(user_ids))
    if not user_ids:
        return {}
    try:
        response = reviews_request("POST", "/ratings", {"userIds": user_ids, "as": role})
        ratings = response.json().get("ratings") if response.status_code == 200 else None
        if not isinstance(ratings, dict):
            raise ValueError(f"reviews_svc answered {response.status_code}")
        return ratings
    except (requests.RequestException, ValueError, AttributeError) as error:
        current_app.logger.warning("Ratings lookup failed (%s)", type(error).__name__)
        return None
