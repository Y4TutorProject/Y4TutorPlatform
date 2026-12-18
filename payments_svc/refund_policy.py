from datetime import datetime, timedelta

FREE_CANCELLATION = timedelta(hours=24)
REVIEW_TIME = timedelta(hours=24)


def needs_tutor_review(session):
    """Whether the tutor may dispute the refund: the student cancelled less than 24 hours before the start.

    Everyone else's cancellations are refunded in full.
    """
    if session.get("cancelledBy") != "student":
        return False
    try:
        notice = datetime.fromisoformat(session["startTime"]) - datetime.fromisoformat(session["cancelledAt"])
    except (KeyError, TypeError, ValueError):
        return False
    return notice < FREE_CANCELLATION
