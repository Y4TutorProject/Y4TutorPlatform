"""Holding a student's sessions during an account review, and rescheduling any session (YGPT-147)."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

from sessions_svc import worker
from tests.test_sessions_svc import (  # noqa: F401  (fixtures)
    MODERATION_SECRET, accounts, book, client, dao, make_client, signed_get, signed_post, start_in_the_past, waiting_events,
)

LATER = {"startTime": "2999-12-05T10:00:00+00:00", "endTime": "2999-12-05T11:00:00+00:00"}


def moderation_post(client, path, payload):
    body = json.dumps(payload).encode()
    signature = hmac.new(MODERATION_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post(path, data=body, headers={"Content-Type": "application/json", "X-Moderation-Signature": signature})


def hold(client, user_id="student-1"):
    return moderation_post(client, "/internal/hold-upcoming", {"userId": user_id, "ticketId": "t1"})


def release(client, user_id="student-1"):
    return moderation_post(client, "/internal/release-holds", {"userId": user_id})


def soon(dao, session_id, hours):
    """Move a session to start in this many hours."""
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=hours)
    dao.sessions.update_one({"id": session_id}, {"$set": {
        "startTime": start.isoformat(), "endTime": (start + timedelta(hours=1)).isoformat()}})


def test_only_the_students_upcoming_sessions_are_held(client, dao):
    learning = book(client)["id"]
    teaching = book(client, tutorId="student-1", studentId="student-2")["id"]
    started = book(client)["id"]
    start_in_the_past(dao, started)

    response = hold(client)
    assert [s["id"] for s in response.json["sessions"]] == [learning]
    assert dao.get_session(learning).hold["status"] == "held"
    assert dao.get_session(teaching).hold is None and dao.get_session(started).hold is None
    assert hold(client).json == response.json  # safe to repeat
    assert moderation_post(client, "/internal/hold-upcoming", {"userId": "student-1"}).status_code == 400
    assert signed_post(client, "/internal/hold-upcoming", {"userId": "student-1", "ticketId": "t1"}).status_code == 401


def test_a_held_session_is_not_completed_so_its_tutor_is_not_paid(client, dao):
    session_id = book(client)["id"]
    hold(client)
    start_in_the_past(dao, session_id)
    worker.complete_ended(dao, {}, datetime.now(timezone.utc))
    assert dao.get_session(session_id).status.value == "booked"


def test_tutors_are_told_not_to_attend_72_hours_before(client, dao):
    near, far = book(client)["id"], book(client)["id"]
    soon(dao, near, 71)
    soon(dao, far, 73)
    hold(client)
    worker.mark_pending_changes(dao, datetime.now(timezone.utc))
    assert dao.get_session(near).hold["pendingChangeAt"]
    assert dao.get_session(far).hold["pendingChangeAt"] is None


def test_held_sessions_cannot_be_moved_or_continued(client, dao):
    session_id = book(client)["id"]
    hold(client)
    assert signed_post(client, f"/sessions/{session_id}/reschedule", {"userId": "student-1", **LATER}).status_code == 409
    assert signed_post(client, f"/sessions/{session_id}/continue", {"userId": "student-1"}).status_code == 409


def test_a_student_let_back_in_continues_as_planned(client, dao):
    session_id = book(client)["id"]
    hold(client)
    assert release(client).json["sessions"][0]["hold"]["status"] == "choose"
    path = f"/sessions/{session_id}/continue"
    assert signed_post(client, path, {"userId": "tutor-1"}).status_code == 403
    assert signed_post(client, path, {"userId": "student-1"}).json["hold"] is None
    assert signed_post(client, path, {"userId": "student-1"}).status_code == 409


def test_a_session_whose_time_passed_cannot_continue_but_can_be_cancelled(dao):
    client = make_client(dao, PAYMENTS_API_URL="http://payments")
    session_id = book(client)["id"]
    hold(client)
    start_in_the_past(dao, session_id)
    release(client)
    assert signed_post(client, f"/sessions/{session_id}/continue", {"userId": "student-1"}).status_code == 409
    cancelled = signed_post(client, f"/sessions/{session_id}/cancel", {"userId": "student-1"}).json
    assert (cancelled["status"], cancelled["cancelledAfterReview"]) == ("cancelled", True)
    assert waiting_events(dao)[-1] == ("PAYMENTS_API_URL", "session.cancelled")


def test_an_ordinary_cancellation_is_not_after_a_review(client, dao):
    session_id = book(client)["id"]
    assert signed_post(client, f"/sessions/{session_id}/cancel", {"userId": "student-1"}).json["cancelledAfterReview"] is False


def test_the_tutor_cancelling_a_held_session_is_a_normal_cancellation(client, dao):
    session_id = book(client)["id"]
    hold(client)
    cancelled = signed_post(client, f"/sessions/{session_id}/cancel", {"userId": "tutor-1"}).json
    assert (cancelled["cancelledBy"], cancelled["cancelledAfterReview"]) == ("tutor", False)


def test_closing_the_account_cancels_held_sessions_even_after_their_time(client, dao):
    session_id = book(client)["id"]
    hold(client)
    start_in_the_past(dao, session_id)
    body = {"userId": "student-1", "ticketId": "t1", "tutorOnly": False}
    assert [s["id"] for s in moderation_post(client, "/internal/cancel-upcoming", body).json["sessions"]] == [session_id]


def test_rescheduling_needs_the_other_person(client, dao):
    session_id = book(client)["id"]
    path = f"/sessions/{session_id}/reschedule"
    asked = signed_post(client, path, {"userId": "student-1", **LATER}).json["reschedule"]
    assert (asked["proposedBy"], asked["startTime"]) == ("student", LATER["startTime"])
    answer = f"{path}/answer"
    assert signed_post(client, answer, {"userId": "student-1", "accept": True}).status_code == 403
    moved = signed_post(client, answer, {"userId": "tutor-1", "accept": True}).json
    assert (moved["startTime"], moved["endTime"], moved["reschedule"]) == (LATER["startTime"], LATER["endTime"], None)
    assert signed_post(client, answer, {"userId": "tutor-1", "accept": True}).status_code == 409

    # The list shows the session's new time.
    listed = signed_get(client, "/users/student-1/sessions").json["proposals"][0]
    assert listed["startTime"] == LATER["startTime"]


def test_the_tutor_can_propose_another_time_or_decline(client, dao):
    session_id = book(client)["id"]
    path = f"/sessions/{session_id}/reschedule"
    signed_post(client, path, {"userId": "student-1", **LATER})
    other = {"startTime": "2999-12-06T10:00:00+00:00", "endTime": "2999-12-06T11:00:00+00:00"}
    assert signed_post(client, path, {"userId": "tutor-1", **other}).json["reschedule"]["proposedBy"] == "tutor"
    declined = signed_post(client, f"{path}/answer", {"userId": "student-1", "accept": False}).json
    assert declined["reschedule"] is None and declined["startTime"] == "2999-12-01T10:00:00+00:00"


def test_rescheduling_after_a_review_ends_the_hold(client, dao):
    session_id = book(client)["id"]
    hold(client)
    release(client)
    path = f"/sessions/{session_id}/reschedule"
    signed_post(client, path, {"userId": "student-1", **LATER})
    assert dao.get_session(session_id).hold["status"] == "choose"
    assert signed_post(client, f"{path}/answer", {"userId": "tutor-1", "accept": True}).json["hold"] is None


def test_bad_new_times_are_refused(client, dao):
    session_id = book(client)["id"]
    path = f"/sessions/{session_id}/reschedule"
    for times in ({}, {"startTime": "2020-01-01T10:00:00+00:00", "endTime": "2020-01-01T11:00:00+00:00"},
                  {"startTime": LATER["endTime"], "endTime": LATER["startTime"]},
                  {"startTime": "2999-12-01T10:00:00+00:00", "endTime": "2999-12-01T11:00:00+00:00"}):
        assert signed_post(client, path, {"userId": "student-1", **times}).status_code == 400
    assert signed_post(client, path, {"userId": "someone", **LATER}).status_code == 403
    assert signed_post(client, f"{path}/answer", {"userId": "tutor-1", "accept": True}).status_code == 409
    assert signed_post(client, f"{path}/answer", {"userId": "tutor-1", "accept": "yes"}).status_code == 400
    start_in_the_past(dao, session_id)
    assert signed_post(client, path, {"userId": "student-1", **LATER}).status_code == 409


def test_cancelling_drops_a_waiting_new_time(client, dao):
    session_id = book(client)["id"]
    signed_post(client, f"/sessions/{session_id}/reschedule", {"userId": "student-1", **LATER})
    assert signed_post(client, f"/sessions/{session_id}/cancel", {"userId": "tutor-1"}).json["reschedule"] is None


# Rescheduling instead of cancelling, and new prices (decision 036)

def payments_post(client, path, payload):
    from tests.test_sessions_svc import EVENTS_SECRET
    body = json.dumps(payload).encode()
    signature = hmac.new(EVENTS_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post(path, data=body, headers={"Content-Type": "application/json", "X-Payments-Signature": signature})


def ask_instead(client, session_id, **changes):
    response = signed_post(client, f"/sessions/{session_id}/reschedule",
                           {"userId": "student-1", **LATER, "insteadOfCancelling": True, **changes})
    assert response.status_code == 200, response.json
    return response.json["reschedule"]


def answer(client, session_id, user_id, accept, **changes):
    return signed_post(client, f"/sessions/{session_id}/reschedule/answer", {"userId": user_id, "accept": accept, **changes})


def test_the_tutor_declining_a_reschedule_instead_of_cancelling_cancels_it(dao):
    client = make_client(dao, PAYMENTS_API_URL="http://payments")
    session_id = book(client)["id"]
    asked = ask_instead(client, session_id)
    assert asked["insteadOfCancelling"] is True and asked["cancelAskedAt"]
    cancelled = answer(client, session_id, "tutor-1", False).json
    assert (cancelled["status"], cancelled["cancelledBy"], cancelled["cancelNoticeFrom"]) == (
        "cancelled", "student", asked["cancelAskedAt"])
    assert waiting_events(dao)[-1] == ("PAYMENTS_API_URL", "session.cancelled")


def test_only_the_student_asks_instead_of_cancelling_and_only_the_tutor_sets_a_price(client, dao):
    session_id = book(client)["id"]
    path = f"/sessions/{session_id}/reschedule"
    assert signed_post(client, path, {"userId": "tutor-1", **LATER, "insteadOfCancelling": True}).status_code == 400
    assert signed_post(client, path, {"userId": "student-1", **LATER, "price": 3000}).status_code == 400
    assert signed_post(client, path, {"userId": "tutor-1", **LATER, "price": 10}).status_code == 400


def test_a_counter_proposal_keeps_when_the_student_first_asked(client, dao):
    session_id = book(client)["id"]
    asked = ask_instead(client, session_id)
    other = {"startTime": "2999-12-06T10:00:00+00:00", "endTime": "2999-12-06T11:00:00+00:00"}
    countered = signed_post(client, f"/sessions/{session_id}/reschedule", {"userId": "tutor-1", **other}).json["reschedule"]
    assert (countered["insteadOfCancelling"], countered["cancelAskedAt"]) == (True, asked["cancelAskedAt"])
    # The student cancels instead, and is refunded as if they cancelled when they first asked.
    cancelled = signed_post(client, f"/sessions/{session_id}/cancel", {"userId": "student-1"}).json
    assert cancelled["cancelNoticeFrom"] == asked["cancelAskedAt"]


def test_a_higher_price_is_paid_before_the_session_moves(client, dao):
    session_id = book(client)["id"]
    asked = ask_instead(client, session_id)
    priced = answer(client, session_id, "tutor-1", True, price=3000).json["reschedule"]
    assert (priced["tutorAccepted"], priced["price"]) == (True, 3000)
    assert answer(client, session_id, "tutor-1", True).status_code == 403  # now the student answers
    assert answer(client, session_id, "student-1", True).status_code == 409  # pay first

    paid = {"sessionId": session_id, "at": asked["at"], "price": 3000}
    assert payments_post(client, "/internal/payments/reschedule-paid", {**paid, "at": "other"}).status_code == 409
    moved = payments_post(client, "/internal/payments/reschedule-paid", paid).json
    assert (moved["startTime"], moved["price"], moved["reschedule"], moved["lastRepricedAt"]) == (
        LATER["startTime"], 3000, None, asked["at"])
    assert payments_post(client, "/internal/payments/reschedule-paid", paid).status_code == 200  # safe to repeat
    assert signed_get(client, "/users/student-1/sessions").json["proposals"][0]["price"] == 3000


def test_a_lower_price_moves_the_session_and_tells_payments(dao):
    client = make_client(dao, PAYMENTS_API_URL="http://payments")
    session_id = book(client)["id"]
    ask_instead(client, session_id)
    answer(client, session_id, "tutor-1", True, price=2000)
    moved = answer(client, session_id, "student-1", True).json
    assert (moved["price"], moved["startTime"]) == (2000, LATER["startTime"])
    assert waiting_events(dao)[-1] == ("PAYMENTS_API_URL", "session.repriced")


def test_the_student_can_keep_the_original_time_instead_of_a_new_price(client, dao):
    session_id = book(client)["id"]
    ask_instead(client, session_id)
    answer(client, session_id, "tutor-1", True, price=3000)
    kept = answer(client, session_id, "student-1", False).json
    assert (kept["status"], kept["price"], kept["reschedule"]) == ("booked", 2500, None)


def test_the_same_price_moves_it_straight_away(client, dao):
    session_id = book(client)["id"]
    ask_instead(client, session_id)
    moved = answer(client, session_id, "tutor-1", True, price=2500).json
    assert (moved["startTime"], moved["reschedule"]) == (LATER["startTime"], None)


def test_an_unanswered_reschedule_instead_of_cancelling_cancels_at_the_start(dao):
    client = make_client(dao, PAYMENTS_API_URL="http://payments")
    session_id = book(client)["id"]
    asked = ask_instead(client, session_id)
    start_in_the_past(dao, session_id)
    worker.cancel_unanswered(dao, {}, datetime.now(timezone.utc))
    cancelled = dao.get_session(session_id)
    assert (cancelled.status.value, cancelled.cancelledBy, cancelled.cancelNoticeFrom) == (
        "cancelled", "student", asked["cancelAskedAt"])
