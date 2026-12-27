from datetime import datetime, timedelta, timezone

FREE_CANCELLATION = timedelta(hours=24)
REVIEW_TIME = timedelta(hours=24)
# EU and Irish consumer law give 14 days from booking to cancel a service bought online for a full
# refund. No cancellation fee can be charged in that time (decision 035).
COOLING_OFF = timedelta(days=14)
REVIEW_TIME = timedelta(hours=24)
DISPUTE_PERIOD = timedelta(hours=24)


# The fixed part of the cancellation fee: Stripe's fee for a non-EU card on the price, rounded to the
# nearest euro, plus a hosting fee. The same for every payment method, so it is not a card surcharge.
# Stripe's Irish price for non-EU cards is 3.25% + €0.25 (stripe.com/ie/pricing). Update it if Stripe changes it.
NON_EU_CARD_BASIS_POINTS = 325
NON_EU_CARD_FIXED = 25
HOSTING_FEE = 100


def fixed_fee(price):
    """In cents. Always more than the card fee, as rounding moves it by 50 cents at most."""
    card_fee_times_10000 = price * NON_EU_CARD_BASIS_POINTS + NON_EU_CARD_FIXED * 10000
    return (card_fee_times_10000 + 500_000) // 1_000_000 * 100 + HOSTING_FEE


def cancellation_fees(price, platform_percent):
    """What a student pays to cancel: {"fixedFee", "early", "late"}.

    24 hours or more before the start they pay the fixed fee. Later, the platform's share as well.
    Neither is more than the price. The tutor gets none of it, but can dispute a late one (decision 036).
    """
    fixed = fixed_fee(price)
    return {"fixedFee": fixed, "early": min(fixed, price),
            "late": min(fixed + price * platform_percent // 100, price)}


def charges_cancellation_fee(session):
    """Whether a cancellation is the student's own. Tutor and admin cancellations are refunded in full,
    as are a student's after their account review, as the platform held the session (decision 034).
    Within the cooling-off period, see in_cooling_off, a student's are too.
    """
    return session.get("cancelledBy") == "student" and not session.get("cancelledAfterReview")


def cooling_off_end(payment):
    """When the student can no longer cancel for free: 14 days after they paid, or None if unpaid."""
    try:
        return (datetime.fromisoformat(payment["paidAt"]) + COOLING_OFF).isoformat()
    except (KeyError, TypeError, ValueError):
        return None


def asked_at(session):
    """When the student asked to cancel. If they asked to reschedule instead and it did not happen,
    that is when they first asked, so a slow answer cannot make their refund smaller.
    """
    return session.get("cancelNoticeFrom") or session["cancelledAt"]


def in_cooling_off(payment, session):
    """Whether the student cancelled within 14 days of paying. An unknown time counts, so no fee is charged."""
    try:
        return datetime.fromisoformat(asked_at(session)) < datetime.fromisoformat(payment["paidAt"]) + COOLING_OFF
    except (KeyError, TypeError, ValueError):
        return True


def is_late(session):
    """Whether it was cancelled less than 24 hours before the start, or after it."""
    try:
        notice = datetime.fromisoformat(session["startTime"]) - datetime.fromisoformat(asked_at(session))
    except (KeyError, TypeError, ValueError):
        return True
    return notice < FREE_CANCELLATION


def most_a_tutor_can_win(price):
    """A tutor disputing a late cancellation gets at most half the price, so the student always gets some back."""
    return price // 2


def dispute_period_end(session, now):
    """24 hours after the scheduled end time. The tutor is not paid before this."""
    try:
        end = datetime.fromisoformat(session["endTime"]).astimezone(timezone.utc)
    except (KeyError, TypeError, ValueError):
        end = now
    return end + DISPUTE_PERIOD
