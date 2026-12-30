import json
import math
from collections.abc import Mapping
from urllib.request import Request

from flask import current_app

from .users_client import session_headers

# How far reviews can move a tutor up or down the list, in match points, and how many reviews it
# takes to count for half of that (decision 039).
RATING_WEIGHT = 10
RATING_CONFIDENCE = 5


def ranking_score(similarity, rating=None):
    """Where a tutor goes in the list: their match, moved a little by their reviews.

    A 3-star average moves nothing, 5 stars moves up and 1 star down, by up to RATING_WEIGHT
    points as reviews add up. One review moves under 2 points. Tutors without a match go last.
    The match shown to students is not changed.
    """
    if similarity is None:
        return -1
    if not rating or not rating.get("count") or rating.get("average") is None:
        return similarity
    trust = rating["count"] / (rating["count"] + RATING_CONFIDENCE)
    return similarity + RATING_WEIGHT * (rating["average"] - 3) / 2 * trust


def _finite_float(value) -> float:
    """Converts a value to a finite float.

    Args:
        value (int | float): The value to convert to a finite float.

    Raises:
        ValueError: If the value is not a number.
        ValueError: If the value is not finite.

    Returns:
        float: The finite float representation of the value.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Preference values must be numbers")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Preference values must be finite")
    return number


def _clean(prefs) -> dict[str, float]:
    """Cleans and validates preference data.

    Args:
        prefs (Mapping): The raw preference data to clean.

    Raises:
        ValueError: If the preferences are not a mapping or contain invalid values.

    Returns:
        dict[str, float]: The cleaned and validated preference data.
    """
    if not isinstance(prefs, Mapping):
        raise ValueError("Preferences must be an object")
    return {str(k): _finite_float(v) for k, v in prefs.items()}


def build_payload(student_prefs, tutors: list[dict]) -> dict:
    """tutors: [{tutor_id: {pref: value}}, ...]"""
    student = _clean(student_prefs)

    tutor_items = []
    for t in tutors:
        tutor_id, prefs = next(iter(t.items()))
        if not tutor_id:
            raise ValueError("Tutor ID is missing")
        tutor_items.append((tutor_id, _clean(prefs)))

    feature_order = sorted(set(student).union(*(p for _, p in tutor_items)))

    def vec(prefs):
        return [prefs.get(k, 0.0) for k in feature_order]

    return {
        "student_vector": vec(student),
        "tutors": {tid: vec(p) for tid, p in tutor_items},
    }


def get_recommendations(payload: dict):
    req = Request(
        current_app.config["MATCHING_API_URL"].rstrip("/") + "/get-recommendations",
        data=json.dumps(payload, allow_nan=False).encode("utf-8"),
        headers={**session_headers(), "Content-Type": "application/json"},
        method="POST",
    )
    with current_app.extensions["users_opener"].open(req, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def get_similarity_scores(student_prefs, tutors: list[dict]) -> dict[str, float]:
    """Returns {tutor_id: similarity}."""
    results = get_recommendations(build_payload(student_prefs, tutors))
    return {tutor_id: similarity for tutor_id, similarity in results}