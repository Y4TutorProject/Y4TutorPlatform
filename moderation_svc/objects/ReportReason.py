from enum import Enum

class ReportReason(Enum):
    HARASSMENT = "harassment"
    SPAM = "spam"
    INAPPROPRIATE = "inappropriate"
    OTHER = "other"
    # Raised by reviews_svc, not by people (YGPT-89): someone got, or gave, many low reviews.
    LOW_RATINGS = "low_ratings"
    HARSH_REVIEWS = "harsh_reviews"


# What a person can choose when reporting something.
PERSON_REASONS = (ReportReason.HARASSMENT, ReportReason.SPAM, ReportReason.INAPPROPRIATE, ReportReason.OTHER)
# Automatic reasons, and what each ticket is about.
AUTOMATIC_REASONS = {
    ReportReason.LOW_RATINGS: "got",
    ReportReason.HARSH_REVIEWS: "gave",
}
