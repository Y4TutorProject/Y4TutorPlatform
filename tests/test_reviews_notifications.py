"""Reviews tells people when they can review a session and when they get a review."""
from datetime import datetime, timedelta, timezone

import pytest

from reviews_svc.app import create_app
from reviews_svc.notifications_client import NotificationsClient, NotificationsUnavailable, day
from test_reviews_svc import (  # noqa: F401 (fixtures)
    DASHBOARD_SECRET, EVENTS_SECRET, SESSION, complete, dao, moderation, review, send,
)


class FakeNotifications:
    """Stands in for notification_svc. `answer` is True (saved), False (refused) or an error."""

    configured = True

    def __init__(self):
        self.sent, self.answer, self.retries = [], True, []

    def send(self, key, kind, recipient_id, role, payload, retry=False):
        self.retries.append((key, retry))
        if isinstance(self.answer, Exception):
            raise self.answer
        self.sent.append((kind, recipient_id, role, payload))
        return self.answer


@pytest.fixture
def notifications():
    return FakeNotifications()


@pytest.fixture
def client(dao, moderation, notifications):
    return create_app({"EVENTS_SHARED_SECRET": EVENTS_SECRET, "DASHBOARD_SHARED_SECRET": DASHBOARD_SECRET,
                       "MODERATION_SHARED_SECRET": "moderation-secret"},
                      dao=dao, moderation=moderation, notifications=notifications).test_client()


def test_both_people_are_asked_to_review_a_completed_session(client, notifications):
    send(client, {"event": "session.completed", "session": SESSION})
    send(client, {"event": "session.completed", "session": SESSION})  # sent again

    assert notifications.sent == [
        ("review_requested", "student-1", "student", {"session_date": "1 December", "closes_on": "15 December"}),
        ("review_requested", "tutor-1", "tutor", {"session_date": "1 December", "closes_on": "15 December"}),
    ]


def test_without_a_start_time_the_end_time_gives_the_date(client, notifications):
    send(client, {"event": "session.completed", "session": {**SESSION, "startTime": None}})
    assert notifications.sent[0][3]["session_date"] == "1 December"


@pytest.mark.parametrize("reviewer, reviewee, role", [("student-1", "tutor-1", "tutor"),
                                                      ("tutor-1", "student-1", "student")])
def test_the_person_reviewed_is_told_their_rating(client, notifications, reviewer, reviewee, role):
    complete(client)
    notifications.sent.clear()
    assert review(client, reviewer=reviewer, rating=4).status_code == 201

    assert notifications.sent == [("review_received", reviewee, role, {"rating": 4})]


def test_a_refused_review_is_not_told_about(client, notifications):
    complete(client)
    review(client)
    notifications.sent.clear()
    assert review(client).status_code == 409
    assert notifications.sent == []


def test_when_notification_svc_is_down_reviews_still_save_and_it_is_sent_later(client, dao, notifications):
    complete(client)
    notifications.answer = NotificationsUnavailable("down")
    assert review(client).status_code == 201

    notifications.answer = True
    notifications.sent.clear()
    review(client, reviewer="tutor-1", rating=3)
    assert [(kind, rid) for kind, rid, *_ in notifications.sent] == [
        ("review_received", "tutor-1"), ("review_received", "student-1")]
    first = next(key for key, _ in notifications.retries if key.startswith("review_received"))
    assert [(key, retry) for key, retry in notifications.retries if key == first] == [(first, False), (first, True)]


def test_a_refused_notification_is_not_tried_again(client, dao, notifications):
    notifications.answer = False
    complete(client)
    notifications.answer = True
    notifications.sent.clear()
    review(client)

    assert [kind for kind, *_ in notifications.sent] == ["review_received"]
    assert {n["status"] for n in dao.notifications.find({"kind": "review_requested"})} == {"refused"}


def test_without_notification_svc_set_up_they_are_dropped(dao):
    client = create_app({"EVENTS_SHARED_SECRET": EVENTS_SECRET}, dao=dao).test_client()
    send(client, {"event": "session.completed", "session": SESSION})
    assert {n["status"] for n in dao.notifications.find()} == {"not_sent"}


def test_one_not_sent_within_a_day_is_dropped(client, dao, notifications):
    dao.queue_notification("old", "review_received", "tutor-1", "tutor", {"rating": 5},
                           datetime.now(timezone.utc) - timedelta(hours=25))
    complete(client)
    assert [kind for kind, *_ in notifications.sent] == ["review_requested", "review_requested"]
    assert dao.notifications.find_one({"key": "old"})["status"] == "expired"


def test_day_is_in_irish_time():
    assert day("2027-07-01T23:30:00+00:00") == "2 July"
    assert day(None) is None


def test_client_needs_its_settings():
    assert not NotificationsClient(None, "secret").configured
    with pytest.raises(NotificationsUnavailable):
        NotificationsClient("", "").send("k", "review_received", "u", "tutor", {})
