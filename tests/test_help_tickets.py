import pytest

from moderation_svc import help_tickets
from test_moderation_svc import dao  # noqa: F401
from test_moderation_tickets import (  # noqa: F401
    COLLEGE_ADMIN, OTHER_ADMIN, PLATFORM_ADMIN, STUDENT, accounts, auth, client, payments, post, sessions,
)
from moderation_svc.payments_client import PaymentRefused, PaymentsUnavailable

OTHER_STUDENT = {**STUDENT, "id": "s2", "username": "student2"}
REQUEST = {"subject": " Missing module ", "message": " I cannot see Databases. "}


def ask(client, auth, user=STUDENT, **changes):
    auth.user = user
    response = post(client, "/help-tickets", {**REQUEST, **changes})
    assert response.status_code == 201, response.json
    return response.json


def listed(client, auth, user, query="?view=queue"):
    auth.user = user
    response = client.get("/help-tickets" + query)
    assert response.status_code == 200, response.json
    return [t["id"] for t in response.json["tickets"]]


def test_student_ticket_goes_to_their_college_admins(client, auth):
    ticket = ask(client, auth)
    assert (ticket["level"], ticket["collegeId"], ticket["status"]) == ("college", "college-1", "open")
    assert ticket["subject"] == "Missing module"
    assert ticket["messages"][0]["text"] == "I cannot see Databases."
    assert ticket["canAct"] is False
    assert listed(client, auth, COLLEGE_ADMIN) == [ticket["id"]]
    assert listed(client, auth, OTHER_ADMIN) == []


def test_college_admin_ticket_goes_to_platform_admins(client, auth):
    ticket = ask(client, auth, COLLEGE_ADMIN)
    assert ticket["level"] == "platform"
    assert listed(client, auth, PLATFORM_ADMIN) == [ticket["id"]]
    # They also see it with their college's tickets, but nobody else in the college does.
    assert listed(client, auth, COLLEGE_ADMIN) == [ticket["id"]]
    assert listed(client, auth, COLLEGE_ADMIN, "") == [ticket["id"]]
    assert listed(client, auth, {**COLLEGE_ADMIN, "id": "a9"}) == []


def test_platform_admins_read_college_tickets_but_cannot_change_them(client, auth):
    ticket = ask(client, auth)
    path = f"/help-tickets/{ticket['id']}"
    auth.user = COLLEGE_ADMIN
    post(client, path + "/notes", {"note": "Checking."})
    assert listed(client, auth, PLATFORM_ADMIN) == [ticket["id"]]
    detail = client.get(path).json
    assert detail["canAct"] is False
    assert detail["notes"][0]["text"] == "Checking."
    for action in ("notes", "status", "escalate", "replies"):
        body = {"note": "x", "status": "resolved", "message": "x"}
        assert post(client, f"{path}/{action}", body).status_code == 403


def test_request_cannot_choose_its_college_or_level(client, auth):
    ticket = ask(client, auth, level="platform", collegeId="college-2", requesterId="someone")
    assert (ticket["level"], ticket["collegeId"], ticket["requesterId"]) == ("college", "college-1", "s1")


@pytest.mark.parametrize("user", [PLATFORM_ADMIN, {**STUDENT, "college_id": None}])
def test_accounts_with_nobody_to_ask_are_refused(client, auth, user):
    auth.user = user
    assert post(client, "/help-tickets", REQUEST).status_code == 403


@pytest.mark.parametrize("change", [{"subject": " "}, {"subject": 5}, {"subject": "x" * 121},
                                    {"message": ""}, {"message": None}, {"message": "x" * 2001}])
def test_invalid_requests_are_rejected(client, auth, change):
    auth.user = STUDENT
    assert post(client, "/help-tickets", {**REQUEST, **change}).status_code == 400


def test_hourly_limit(client, auth, monkeypatch):
    monkeypatch.setattr(help_tickets, "HELP_TICKET_LIMIT", 1)
    ask(client, auth)
    assert post(client, "/help-tickets", REQUEST).status_code == 429
    ask(client, auth, OTHER_STUDENT)


@pytest.mark.parametrize("user", [OTHER_STUDENT, OTHER_ADMIN])
def test_other_people_cannot_open_or_change_a_ticket(client, auth, user):
    path = f"/help-tickets/{ask(client, auth)['id']}"
    auth.user = user
    assert client.get(path).status_code == 404
    assert post(client, path + "/replies", {"message": "hi"}).status_code == 404
    for action in ("notes", "status", "escalate"):
        assert post(client, f"{path}/{action}", {"note": "x", "status": "resolved"}).status_code == 404


def test_students_have_no_queue(client, auth):
    auth.user = STUDENT
    assert client.get("/help-tickets?view=queue").status_code == 403


def test_ticket_is_worked_on_like_a_report(client, auth):
    path = f"/help-tickets/{ask(client, auth)['id']}"
    auth.user = COLLEGE_ADMIN
    started = post(client, path + "/status", {"status": "in_progress", "note": "Checking Moodle."})
    assert started.status_code == 200
    assert started.json["status"] == "in_progress"
    assert started.json["notes"][0]["text"] == "Checking Moodle."
    assert post(client, path + "/status", {"status": "in_progress"}).status_code == 400
    assert post(client, path + "/notes", {"note": "Synced."}).status_code == 201
    done = post(client, path + "/status", {"status": "resolved"}).json
    assert (done["status"], done["resolution"]["byId"]) == ("resolved", "a1")
    for action in ("status", "notes", "escalate", "replies"):
        body = {"status": "dismissed", "note": "late", "message": "late"}
        assert post(client, f"{path}/{action}", body).status_code == 409


@pytest.mark.parametrize("status", [None, "open", "closed", ["resolved"]])
def test_invalid_statuses_are_rejected(client, auth, status):
    path = f"/help-tickets/{ask(client, auth)['id']}"
    auth.user = COLLEGE_ADMIN
    assert post(client, path + "/status", {"status": status}).status_code == 400


def test_both_sides_reply(client, auth):
    path = f"/help-tickets/{ask(client, auth)['id']}"
    auth.user = COLLEGE_ADMIN
    assert post(client, path + "/replies", {"message": "Looking now."}).status_code == 201
    auth.user = STUDENT
    detail = post(client, path + "/replies", {"message": "Thanks"}).json
    assert [(m["text"], m["fromAdmin"]) for m in detail["messages"]] == [
        ("I cannot see Databases.", False), ("Looking now.", True), ("Thanks", False)]


def test_requesters_cannot_change_their_ticket_or_see_notes(client, auth):
    for requester, admin in ((STUDENT, COLLEGE_ADMIN), (COLLEGE_ADMIN, PLATFORM_ADMIN)):
        path = f"/help-tickets/{ask(client, auth, requester)['id']}"
        auth.user = admin
        post(client, path + "/status", {"status": "in_progress", "note": "private"})
        auth.user = requester
        for response in (client.get(path), client.get("/help-tickets"),
                         post(client, path + "/replies", {"message": "Any news?"})):
            assert response.status_code < 300
            assert "private" not in response.text and "notes" not in response.text
        for action in ("notes", "status", "escalate"):
            assert post(client, f"{path}/{action}", {"note": "x", "status": "resolved"}).status_code == 403


def test_escalated_ticket_moves_to_platform_admins(client, auth):
    ticket = ask(client, auth)
    path = f"/help-tickets/{ticket['id']}"
    auth.user = COLLEGE_ADMIN
    escalated = post(client, path + "/escalate", {"note": "Needs a platform fix."}).json
    assert (escalated["level"], escalated["canAct"]) == ("platform", False)
    # The college can still read it and its notes, but not change it.
    assert listed(client, auth, COLLEGE_ADMIN) == [ticket["id"]]
    assert client.get(path).json["notes"][0]["text"] == "Needs a platform fix."
    assert post(client, path + "/status", {"status": "resolved"}).status_code == 403
    assert post(client, path + "/replies", {"message": "hi"}).status_code == 403
    assert listed(client, auth, OTHER_ADMIN) == []

    assert listed(client, auth, PLATFORM_ADMIN) == [ticket["id"]]
    assert post(client, path + "/escalate").status_code == 400
    assert post(client, path + "/replies", {"message": "Fixed."}).status_code == 201
    assert post(client, path + "/status", {"status": "resolved"}).status_code == 200


def test_change_loses_to_an_escalation_at_the_same_moment(client, auth, dao):
    path = f"/help-tickets/{ask(client, auth)['id']}"
    stale = dao.get_help_ticket(path.split("/")[-1])
    auth.user = COLLEGE_ADMIN
    post(client, path + "/escalate")
    assert dao.update_help_ticket(stale, {"status": "resolved"}) is None


def test_list_filters_and_leaves_out_messages(client, auth):
    first, second = ask(client, auth), ask(client, auth)
    auth.user = COLLEGE_ADMIN
    post(client, f"/help-tickets/{first['id']}/status", {"status": "dismissed"})
    assert listed(client, auth, STUDENT, "?status=dismissed") == [first["id"]]
    assert listed(client, auth, STUDENT, "?status=open") == [second["id"]]
    assert "messages" not in client.get("/help-tickets").json["tickets"][0]
    assert client.get("/help-tickets?status=closed").status_code == 400
    assert client.get("/help-tickets?view=all").status_code == 400


def test_platform_summary_counts_raised_tickets(client, auth):
    escalated = ask(client, auth)
    ask(client, auth, COLLEGE_ADMIN)
    done = ask(client, auth)
    auth.user = COLLEGE_ADMIN
    post(client, f"/help-tickets/{escalated['id']}/escalate")
    post(client, f"/help-tickets/{done['id']}/status", {"status": "resolved"})
    auth.user = PLATFORM_ADMIN
    assert client.get("/tickets/summary").json == {"colleges": {"college-1": {"open": 2, "escalated": 1}}, "noCollege": 0}


def test_sign_in_and_csrf_are_required(client, auth):
    auth.user = STUDENT
    assert client.post("/help-tickets", json=REQUEST).status_code == 400
    client.delete_cookie("tutor_session")
    assert client.get("/help-tickets").status_code == 401


# Session disputes (YGPT-93)

TUTOR = {"id": "t1", "username": "tutor", "roles": ["tutor", "student"], "college_id": "college-1", "email_verified": True}


def dispute(client, auth, user=STUDENT, session_id="session-1", message=" The tutor never joined. "):
    auth.user = user
    return post(client, "/help-tickets/session-disputes", {"sessionId": session_id, "message": message})


def tutor_answers(client, auth, accept, message=None, user=TUTOR):
    auth.user = user
    body = {"sessionId": "session-1", "accept": accept, **({"message": message} if message is not None else {})}
    return post(client, "/help-tickets/session-disputes/answer", body)


def with_admins(client, auth):
    """A complaint the tutor rejected."""
    ticket = dispute(client, auth).json
    assert tutor_answers(client, auth, False, "I was there the whole hour.").status_code == 200
    return ticket


def settle(client, auth, ticket, **body):
    auth.user = COLLEGE_ADMIN
    return post(client, f"/help-tickets/{ticket['id']}/status", {"status": "resolved", **body})


def test_a_complaint_waits_for_the_tutor_before_admins_see_it(client, auth, payments):
    response = dispute(client, auth)
    assert response.status_code == 201
    ticket = response.json
    assert (ticket["subject"], ticket["level"], ticket["collegeId"]) == ("Complaint about a session", "college", "college-1")
    assert ticket["messages"][0]["text"] == "The tutor never joined."
    assert ticket["payment"] == {"sessionId": "session-1", "kind": "complaint", "tutorId": "t1", "studentId": "s1",
                                 "amount": 2500, "stage": "tutor", "answerBy": "2999-01-01T00:00:00+00:00"}
    assert payments.ticket_ids == {"session-1": ticket["id"]}
    assert listed(client, auth, COLLEGE_ADMIN) == []
    auth.user = COLLEGE_ADMIN
    assert client.get(f"/help-tickets/{ticket['id']}").status_code == 404
    assert client.get("/tickets/summary").json  # still answers
    # The tutor can already read it, from their Help page.
    assert listed(client, auth, TUTOR, "") == [ticket["id"]]
    # Raising it again gives back the same ticket.
    again = dispute(client, auth)
    assert (again.status_code, again.json["id"]) == (200, ticket["id"])


def test_tutor_accepts_the_complaint(client, auth, payments):
    ticket = dispute(client, auth).json
    assert tutor_answers(client, auth, True, user=STUDENT).status_code == 404  # only their tutor
    answered = tutor_answers(client, auth, True)
    assert answered.status_code == 200
    assert answered.json["status"] == "resolved"
    assert answered.json["resolution"]["byTutor"] is True
    assert answered.json["resolution"]["payment"] == {"outcome": "refund", "refundAmount": None}
    assert payments.decisions == [("session-1", ticket["id"], "accepted", None)]
    assert tutor_answers(client, auth, False, "Changed my mind").status_code == 409


def test_tutor_rejects_and_both_can_talk_to_admins(client, auth, payments):
    ticket = dispute(client, auth).json
    assert tutor_answers(client, auth, False).status_code == 400  # needs a reason
    assert tutor_answers(client, auth, False, " I was there. ").status_code == 200
    assert listed(client, auth, COLLEGE_ADMIN) == [ticket["id"]]
    path = f"/help-tickets/{ticket['id']}"
    auth.user = COLLEGE_ADMIN
    detail = client.get(path).json
    assert (detail["payment"]["stage"], detail["canAct"]) == ("admins", True)
    assert [m["text"] for m in detail["messages"]] == ["The tutor never joined.", "I was there."]
    post(client, path + "/notes", {"note": "Checking the call log."})
    assert post(client, path + "/replies", {"message": "Can you both send screenshots?"}).status_code == 201
    for person in (STUDENT, TUTOR):
        auth.user = person
        seen = client.get(path).json
        assert "Can you both send screenshots?" in [m["text"] for m in seen["messages"]]
        assert "notes" not in seen
        assert post(client, path + "/replies", {"message": f"From {person['username']}"}).status_code == 201
        assert post(client, path + "/status", {"status": "resolved"}).status_code == 403
    auth.user = {**STUDENT, "id": "someone-else"}
    assert client.get(path).status_code == 404


def test_an_unanswered_complaint_is_closed_by_payments(client, auth):
    from test_moderation_svc import SECRET
    import hashlib, hmac, json
    ticket = dispute(client, auth).json

    def unanswered(ticket_id):
        body = json.dumps({"ticketId": ticket_id}).encode()
        return client.post("/internal/session-disputes/unanswered", data=body, content_type="application/json",
                           headers={"X-Moderation-Signature": hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()})
    assert client.post("/internal/session-disputes/unanswered", json={"ticketId": ticket["id"]}).status_code == 401
    assert unanswered("missing").json == {"closed": False}
    assert unanswered(ticket["id"]).status_code == 200
    assert unanswered(ticket["id"]).status_code == 200
    auth.user = STUDENT
    closed = client.get(f"/help-tickets/{ticket['id']}").json
    assert (closed["status"], closed["resolution"]["tutorDidNotAnswer"]) == ("resolved", True)
    assert tutor_answers(client, auth, True).status_code == 409


def test_a_tutor_disputes_a_refund_straight_to_admins(client, auth):
    ticket = dispute(client, auth, TUTOR).json
    assert (ticket["subject"], ticket["payment"]["kind"], ticket["payment"]["stage"]) == (
        "Tutor disputes a cancellation refund", "refund_dispute", "admins")
    assert listed(client, auth, COLLEGE_ADMIN) == [ticket["id"]]
    assert listed(client, auth, STUDENT, "") == [ticket["id"]]  # the student can follow it


def test_admins_see_both_names(client, auth):
    ticket = with_admins(client, auth)
    auth.user = COLLEGE_ADMIN
    auth.check_reply = (200, {"user": {"username": "someone"}})
    detail = client.get(f"/help-tickets/{ticket['id']}").json
    assert (detail["payment"]["tutorUsername"], detail["payment"]["studentUsername"]) == ("someone", "someone")
    auth.user = STUDENT
    assert "tutorUsername" not in client.get(f"/help-tickets/{ticket['id']}").json["payment"]


@pytest.mark.parametrize("problem, code", [(PaymentRefused("no"), 409), (PaymentsUnavailable("down"), 503)])
def test_no_ticket_when_the_payment_cannot_be_held(client, auth, payments, problem, code):
    payments.answer = problem
    assert dispute(client, auth).status_code == code
    assert listed(client, auth, TUTOR, "") == []


@pytest.mark.parametrize("problem, code", [(PaymentRefused("no"), 409), (PaymentsUnavailable("down"), 503)])
def test_the_tutor_answer_waits_for_payments(client, auth, payments, problem, code):
    ticket = dispute(client, auth).json
    payments.answer = problem
    assert tutor_answers(client, auth, True).status_code == code
    auth.user = STUDENT
    assert client.get(f"/help-tickets/{ticket['id']}").json["payment"]["stage"] == "tutor"


@pytest.mark.parametrize("body", [{"sessionId": ""}, {"sessionId": 5}, {"sessionId": "s", "message": " "}])
def test_bad_disputes_are_refused(client, auth, body):
    auth.user = STUDENT
    assert post(client, "/help-tickets/session-disputes", {"message": "x", **body}).status_code == 400


@pytest.mark.parametrize("user", [PLATFORM_ADMIN, {**STUDENT, "college_id": None}])
def test_accounts_without_a_college_cannot_dispute(client, auth, user):
    assert dispute(client, auth, user).status_code == 403


def test_resolving_needs_a_payment_decision(client, auth, payments):
    ticket = with_admins(client, auth)
    payments.decisions.clear()
    assert settle(client, auth, ticket).status_code == 400
    assert settle(client, auth, ticket, status="dismissed").status_code == 400
    for amount in (0, 2500, "100", None):
        assert settle(client, auth, ticket, paymentOutcome="partial_refund", refundAmount=amount).status_code == 400
    assert payments.decisions == []
    assert post(client, f"/help-tickets/{ticket['id']}/status", {"status": "in_progress"}).status_code == 200
    done = settle(client, auth, ticket, paymentOutcome="partial_refund", refundAmount=1000)
    assert done.status_code == 200
    assert done.json["resolution"]["payment"] == {"outcome": "partial_refund", "refundAmount": 1000}
    assert payments.decisions == [("session-1", ticket["id"], "partial_refund", 1000)]


@pytest.mark.parametrize("problem, code", [(PaymentRefused("no"), 409), (PaymentsUnavailable("down"), 503)])
def test_ticket_stays_open_if_the_payment_cannot_change(client, auth, payments, problem, code):
    ticket = with_admins(client, auth)
    payments.answer = problem
    assert settle(client, auth, ticket, paymentOutcome="refund").status_code == code
    auth.user = STUDENT
    assert client.get(f"/help-tickets/{ticket['id']}").json["status"] == "open"


def test_ordinary_help_tickets_can_still_be_dismissed(client, auth, payments):
    ticket = ask(client, auth)
    assert settle(client, auth, ticket, status="dismissed").status_code == 200
    assert payments.decisions == []


# Automatic tickets about refunds, and refund history (YGPT-93)

def alert(client, secret=None, **changes):
    from test_moderation_svc import SECRET
    import hashlib, hmac, json
    body = json.dumps({"id": "alert-1", "kind": "pair", "people": ["s1", "t1"], "count": 2,
                       "sessionIds": ["a", "b"], "collegeId": "college-1", "chargeback": None, **changes}).encode()
    signature = hmac.new((secret or SECRET).encode(), body, hashlib.sha256).hexdigest()
    return client.post("/internal/refund-alerts", data=body, content_type="application/json",
                       headers={"X-Moderation-Signature": signature})


def test_payments_opens_an_automatic_ticket_for_admins(client, auth):
    assert alert(client, secret="wrong").status_code == 401
    assert alert(client).json == {"opened": True}
    assert alert(client).json == {"opened": False}  # sent again
    assert listed(client, auth, COLLEGE_ADMIN) == ["alert-1"]
    assert listed(client, auth, OTHER_ADMIN) == []
    auth.user = COLLEGE_ADMIN
    ticket = client.get("/help-tickets/alert-1").json
    assert (ticket["subject"], ticket["level"], ticket["requesterId"], ticket["canAct"]) == (
        "Refunds between the same student and tutor", "college", "automatic", True)
    assert "pay each other outside the platform" in ticket["messages"][0]["text"]
    assert ticket["automatic"] == {"kind": "pair", "people": ["s1", "t1"], "count": 2, "sessionIds": ["a", "b"],
                                   "chargeback": None, "underReview": None}
    # The people it is about cannot see it.
    for person in (STUDENT, TUTOR):
        assert listed(client, auth, person, "") == []
        auth.user = person
        assert client.get("/help-tickets/alert-1").status_code == 404
    # An admin can close it without an outcome.
    auth.user = COLLEGE_ADMIN
    assert post(client, "/help-tickets/alert-1/status", {"status": "dismissed"}).status_code == 200


def test_without_a_college_only_platform_admins_see_it(client, auth):
    alert(client, collegeId=None, kind="person", people=["s1"], count=3)
    assert listed(client, auth, COLLEGE_ADMIN) == []
    assert listed(client, auth, PLATFORM_ADMIN) == ["alert-1"]


def test_a_chargeback_ticket_says_what_happens_to_the_money(client, auth):
    alert(client, kind="chargeback", count=1,
          chargeback={"amount": 2500, "reason": "fraudulent", "tip": False, "paidOut": True})
    auth.user = COLLEGE_ADMIN
    ticket = client.get("/help-tickets/alert-1").json
    assert ticket["subject"] == "Chargeback: a student's bank took back a payment"
    text = ticket["messages"][0]["text"]
    assert "€25.00" in text and "fraudulent" in text and "comes off the tutor's next payouts" in text
    assert "under review" in text and "flagged" in text


@pytest.mark.parametrize("changes", [{"kind": "other"}, {"people": []}, {"count": "2"}, {"id": 5}])
def test_bad_alerts_are_refused(client, changes):
    assert alert(client, **changes).status_code == 400


def test_admins_see_both_peoples_refund_history(client, auth, payments):
    alert(client)
    auth.user = COLLEGE_ADMIN
    found = client.get("/help-tickets/alert-1").json["history"]
    assert [person["userId"] for person in found] == ["s1", "t1"]
    with_admins(client, auth)
    auth.user = COLLEGE_ADMIN
    dispute_ticket = listed(client, auth, COLLEGE_ADMIN)[0]
    detail = client.get(f"/help-tickets/{dispute_ticket}").json
    assert [person["userId"] for person in detail["history"]] == ["s1", "t1"]
    # The student and tutor never get it.
    auth.user = STUDENT
    assert "history" not in client.get(f"/help-tickets/{dispute_ticket}").json
    # Ordinary help tickets have no history.
    plain = ask(client, auth)
    auth.user = COLLEGE_ADMIN
    assert "history" not in client.get(f"/help-tickets/{plain['id']}").json


def test_the_ticket_opens_when_history_cannot_be_read(client, auth, payments):
    alert(client)
    payments.history = PaymentsUnavailable("down")
    auth.user = COLLEGE_ADMIN
    response = client.get("/help-tickets/alert-1")
    assert (response.status_code, response.json["history"]) == (200, None)


# A chargeback puts the student under review (YGPT-147)

CHARGEBACK = {"kind": "chargeback", "count": 1, "chargeback": {"amount": 2500, "reason": "fraudulent", "tip": False, "paidOut": False}}


def test_a_chargeback_puts_the_student_under_review(client, auth, accounts, sessions):
    accounts.down = True
    assert alert(client, **CHARGEBACK).status_code == 503  # payments sends it again
    assert listed(client, auth, COLLEGE_ADMIN) == []
    accounts.down, sessions.down = False, True
    assert alert(client, **CHARGEBACK).status_code == 503
    sessions.down = False
    assert alert(client, **CHARGEBACK).json == {"opened": True}
    assert accounts.reviewed == ["s1", "s1"]
    # Their upcoming sessions wait for the outcome.
    assert sessions.held == [("s1", "alert-1")]
    auth.user = COLLEGE_ADMIN
    ticket = client.get("/help-tickets/alert-1").json
    assert ticket["automatic"]["underReview"] == "s1"
    assert "account is under review" in ticket["messages"][0]["text"]
    assert alert(client, **CHARGEBACK).json == {"opened": False}
    assert accounts.reviewed == ["s1", "s1"]


def resolve_review(client, auth, user=COLLEGE_ADMIN, **body):
    auth.user = user
    return post(client, "/help-tickets/alert-1/status", {"status": "resolved", **body})


def test_an_admin_lets_the_student_back_in(client, auth, sessions):
    alert(client, **CHARGEBACK)
    auth.user = COLLEGE_ADMIN
    assert post(client, "/help-tickets/alert-1/status", {"status": "dismissed"}).status_code == 400
    assert resolve_review(client, auth).status_code == 400
    assert resolve_review(client, auth, accountOutcome="delete").status_code == 400
    done = resolve_review(client, auth, accountOutcome="reinstate")
    assert done.status_code == 200
    assert (done.json["resolution"]["account"], done.json["resolution"]["cancelledSessions"]) == ("reinstate", 0)
    assert auth.changes == [("s1", "reinstate")]
    assert sessions.calls == []
    # They choose what happens to each held session.
    assert sessions.released == ["s1"]


def test_the_student_stays_under_review_if_their_sessions_cannot_be_released(client, auth, sessions):
    alert(client, **CHARGEBACK)
    sessions.down = True
    assert resolve_review(client, auth, accountOutcome="reinstate").status_code == 502
    assert auth.changes == []


def test_letting_back_in_someone_already_reinstated_still_resolves(client, auth):
    alert(client, **CHARGEBACK)
    auth.change_reply = (409, {"error": "This account is not suspended or banned."})
    assert resolve_review(client, auth, accountOutcome="reinstate").status_code == 200


def escalated_chargeback(client, auth):
    """Only platform admins can close an account, so the college passes the ticket on."""
    alert(client, **CHARGEBACK)
    auth.user = COLLEGE_ADMIN
    assert post(client, "/help-tickets/alert-1/escalate", {}).status_code == 200


def test_closing_the_account_bans_it_and_refunds_upcoming_sessions(client, auth, sessions, dao):
    escalated_chargeback(client, auth)
    sessions.cancelled = [{"id": "p9", "tutorId": "t1", "studentId": "s1", "startTime": "2999-01-01T10:00:00+00:00"}]
    done = resolve_review(client, auth, PLATFORM_ADMIN, accountOutcome="close")
    assert done.status_code == 200
    assert (done.json["resolution"]["account"], done.json["resolution"]["cancelledSessions"]) == ("close", 1)
    assert auth.changes == [("s1", "ban")]
    # Cancelled by an admin, so each session is refunded in full.
    assert sessions.calls == [("s1", "alert-1", False)]
    assert dao.sanctions.find_one({"id": "p9"})["userId"] == "t1"  # the tutor is told


def test_only_platform_admins_can_close_an_account(client, auth, sessions):
    alert(client, **CHARGEBACK)
    auth.change_reply = (403, {"error": "Platform administrator access required."})
    response = resolve_review(client, auth, accountOutcome="close")
    assert response.status_code == 403
    assert "Platform administrator" in response.json["error"]
    assert sessions.calls == []
    auth.user = COLLEGE_ADMIN
    assert client.get("/help-tickets/alert-1").json["status"] == "open"


def test_the_ticket_stays_open_if_sessions_cannot_be_cancelled(client, auth, sessions):
    escalated_chargeback(client, auth)
    sessions.down = True
    assert resolve_review(client, auth, PLATFORM_ADMIN, accountOutcome="close").status_code == 502
    sessions.down = False
    assert resolve_review(client, auth, PLATFORM_ADMIN, accountOutcome="close").status_code == 200
