"""Reporting and hiding reviews, and automatic tickets for many low reviews (YGPT-89)."""
import hashlib
import hmac
import json

import pytest

from moderation_svc.app import create_app
from moderation_svc.reviews_client import ReviewsUnavailable
from test_moderation_svc import SECRET, dao, file_report  # noqa: F401
from test_moderation_tickets import (  # noqa: F401
    CSRF, PLATFORM_ADMIN, FakeAccounts, FakeAuth, FakePayments, FakeSessions, accounts, auth, sessions,
)

REVIEW_REPORT = {
    "source": "review", "reporterId": "tutor-1", "reportedUserId": "student-1", "collegeId": "college-1",
    "targetId": "review-1", "reason": "harassment", "details": "Not what happened",
    "content": {"text": "\u2605\u2606\u2606\u2606\u2606 1 out of 5. Rude", "fileName": None,
                "sentAt": "2026-12-20T10:00:00+00:00"},
}


def alert(**changes):
    return {"id": "alert-1", "kind": "low_ratings", "userId": "tutor-1", "collegeId": "college-1", "count": 3,
            "days": 30, "reviews": [
                {"rating": 1, "comment": "Late", "createdAt": "2026-12-20T10:00:00+00:00", "otherUserId": "s1",
                 "text": "\u2605\u2606\u2606\u2606\u2606 1 out of 5. Late"},
                {"rating": 2, "comment": None, "createdAt": "2026-12-18T10:00:00+00:00", "otherUserId": "s2",
                 "text": "\u2605\u2605\u2606\u2606\u2606 2 out of 5. No comment."}], **changes}


class FakeReviews:
    def __init__(self):
        self.hidden, self.down = [], False

    def hide(self, review_id, ticket_id):
        if self.down:
            raise ReviewsUnavailable("down")
        self.hidden.append((review_id, ticket_id))


@pytest.fixture
def reviews():
    return FakeReviews()


@pytest.fixture
def client(dao, auth, sessions, accounts, reviews):  # noqa: F811
    dao.setup_database()
    app = create_app({"TESTING": True, "MODERATION_SHARED_SECRET": SECRET}, dao=dao, auth_client=auth,
                     sessions_client=sessions, payments_client=FakePayments(), accounts_client=accounts,
                     reviews_client=reviews)
    client = app.test_client()
    client.set_cookie("tutor_session", "signed-session")
    return client


def send_alert(client, payload, secret=SECRET):
    body = json.dumps(payload).encode()
    return client.post("/internal/review-alerts", data=body, content_type="application/json",
                       headers={"X-Moderation-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()})


def resolve(client, ticket_id, **body):
    return client.post(f"/tickets/{ticket_id}/status", json={"status": "resolved", **body}, headers=CSRF)


# Reports about one review

def test_a_reported_review_opens_a_ticket_that_can_hide_it(client, reviews):
    filed = file_report(client, REVIEW_REPORT).json
    opened = client.get(f"/tickets/{filed['ticketId']}").json
    assert (opened["source"], opened["reportedUserId"], opened["canHideReview"]) == ("review", "student-1", True)
    assert opened["reports"][0]["content"]["text"].endswith("1 out of 5. Rude")

    response = resolve(client, filed["ticketId"], hideReview=True, note="Abusive")
    assert response.status_code == 200
    assert reviews.hidden == [("review-1", filed["ticketId"])]
    assert response.json["resolution"]["hiddenReview"] is True


def test_resolving_without_hiding_leaves_the_review(client, reviews):
    filed = file_report(client, REVIEW_REPORT).json
    response = resolve(client, filed["ticketId"])
    assert response.status_code == 200 and reviews.hidden == []
    assert response.json["resolution"]["hiddenReview"] is False


def test_hiding_and_a_warning_go_together(client, reviews):
    filed = file_report(client, REVIEW_REPORT).json
    response = resolve(client, filed["ticketId"], hideReview=True, action="warn", userMessage="Keep reviews fair.")
    assert response.status_code == 200
    assert response.json["resolution"]["action"] == "warn" and reviews.hidden


def test_if_the_review_cant_be_hidden_the_ticket_stays_open(client, reviews):
    filed = file_report(client, REVIEW_REPORT).json
    reviews.down = True
    response = resolve(client, filed["ticketId"], hideReview=True)
    assert response.status_code == 502
    assert response.json["error"] == "Ticket not changed: the review could not be hidden. Try again."
    assert client.get(f"/tickets/{filed['ticketId']}").json["status"] == "open"


@pytest.mark.parametrize("body", [{"status": "dismissed", "hideReview": True},
                                  {"status": "in_progress", "hideReview": True},
                                  {"status": "resolved", "hideReview": "yes"}])
def test_only_resolving_can_hide(client, reviews, body):
    filed = file_report(client, REVIEW_REPORT).json
    assert client.post(f"/tickets/{filed['ticketId']}/status", json=body, headers=CSRF).status_code == 400
    assert reviews.hidden == []


def test_message_tickets_cannot_hide_reviews(client, reviews):
    filed = file_report(client, {**REVIEW_REPORT, "source": "message", "chatId": "chat-1", "targetId": "m1"}).json
    assert client.get(f"/tickets/{filed['ticketId']}").json["canHideReview"] is False
    assert resolve(client, filed["ticketId"], hideReview=True).status_code == 400


@pytest.mark.parametrize("reason", ["low_ratings", "harsh_reviews"])
def test_people_cannot_use_the_automatic_reasons(client, reason):
    response = file_report(client, {**REVIEW_REPORT, "reason": reason})
    assert response.status_code == 400
    assert response.json["error"] == "reason must be one of: harassment, spam, inappropriate, other"


# Automatic tickets

def test_many_low_reviews_open_an_automatic_ticket_for_the_college(client, reviews):
    response = send_alert(client, alert())
    assert response.status_code == 201
    opened = client.get(f"/tickets/{response.json['ticketId']}").json
    assert (opened["reportedUserId"], opened["collegeId"], opened["reasons"]) == ("tutor-1", "college-1", ["low_ratings"])
    assert opened["canHideReview"] is False
    [filed] = opened["reports"]
    assert filed["reporterUsername"] == "Automatic review check"
    assert filed["details"] == "This person got 3 reviews of 1 or 2 stars in the last 30 days. The reviews are below, newest first."
    assert filed["content"]["text"] == ("2026-12-20: \u2605\u2606\u2606\u2606\u2606 1 out of 5. Late\n"
                                        "2026-12-18: \u2605\u2605\u2606\u2606\u2606 2 out of 5. No comment.")
    # Admins act on the person as with any report.
    assert resolve(client, opened["id"], action="warn", userMessage="Several students had problems.").status_code == 200
    assert reviews.hidden == []


def test_someone_giving_many_low_reviews_gets_their_own_ticket(client):
    low = send_alert(client, alert()).json
    harsh = send_alert(client, alert(kind="harsh_reviews", userId="tutor-1")).json
    assert low["ticketId"] != harsh["ticketId"]
    details = client.get(f"/tickets/{harsh['ticketId']}").json["reports"][0]["details"]
    assert details.startswith("This person gave 3 reviews of 1 or 2 stars")


def test_an_alert_while_the_last_is_still_open_is_not_a_new_ticket(client, dao):
    first = send_alert(client, alert()).json
    again = send_alert(client, alert(id="alert-2", count=5))
    assert again.status_code == 200
    assert again.json == {"ticketId": first["ticketId"], "alreadyOpen": True}
    assert dao.tickets.count_documents({}) == 1


def test_after_the_ticket_is_closed_a_new_alert_opens_a_new_ticket(client):
    first = send_alert(client, alert()).json
    resolve(client, first["ticketId"])
    second = send_alert(client, alert(id="alert-2"))
    assert second.status_code == 201 and second.json["ticketId"] != first["ticketId"]


def test_an_alert_without_a_college_goes_to_platform_admins(client, auth):
    auth.user = PLATFORM_ADMIN
    opened = client.get(f"/tickets/{send_alert(client, alert(collegeId=None)).json['ticketId']}").json
    assert opened["level"] == "platform"


@pytest.mark.parametrize("changes", [
    {"kind": "harassment"}, {"userId": ""}, {"count": "3"}, {"days": 0}, {"reviews": []},
    {"reviews": [{"text": "x"}]}, {"collegeId": 5}])
def test_alerts_are_checked(client, changes):
    assert send_alert(client, alert(**changes)).status_code == 400


def test_alerts_must_be_signed(client):
    assert send_alert(client, alert(), secret="wrong").status_code == 401
