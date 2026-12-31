from datetime import datetime, timezone


def utc_now():
    """Current time as a timezone-aware ISO 8601 UTC string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
