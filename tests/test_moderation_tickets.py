import pytest

from moderation_svc.accounts_client import AccountsUnavailable
from moderation_svc.app import create_app
from moderation_svc.sessions_client import SessionsUnavailable
from moderation_svc.users_auth import AuthenticationError
from test_moderation_svc import MESSAGE_REPORT, SECRET, dao, file_report  # noqa: F401

PLATFORM_ADMIN = {"id": "p1", "username": "platform", "roles": ["platform_admin"], "email_verified": True}
COLLEGE_ADMIN = {"id": "a1", "username": "admin1", "roles": ["college_admin"], "college_id": "college-1",
                 "email_verified": True}
OTHER_ADMIN = {"id": "a2", "username": "admin2", "roles": ["college_admin"], "college_id": "college-2",
               "email_verified": True}
STUDENT = {"id": "s1", "username": "student", "roles": ["student"], "college_id": "college-1", "email_verified": True}
CSRF = {"X-CSRFToken": "token"}


class FakeAuth:
    """Stands in for the users API. Writes need a CSRF token; account changes are recorded."""

    def __init__(self):
        self.user = COLLEGE_ADMIN
        self.changes = []  # (user ID, change)
        self.restricted_reply = (200, {"users": []})
        self.change_reply = (200, {"user": {"status": "suspended"}})
        self.check_reply = (200, {"user": {}})

    def authenticate(self, session_cookie, user_agent):
        if not session_cookie:
            raise AuthenticationError("Authentication required.", 401)
        return self.user

    def verify(self, session_cookie, user_agent, csrf_token):
        user = self.authenticate(session_cookie, user_agent)
        if not csrf_token:
            raise AuthenticationError("Missing, invalid, or expired CSRF token.", 400)
        return user

    def check_can_moderate(self, session_cookie, user_agent, user_id):
        return self.check_reply

    def list_restricted(self, session_cookie, user_agent):
        return self.restricted_reply

    def change_account(self, session_cookie, user_agent, csrf_token, user_id, change):
        self.changes.append((user_id, change))
        return self.change_reply


class FakePayments:
    """Stands in for the payments service. `answer` can be an exception to raise."""

    def __init__(self):
        self.answer, self.ticket_ids, self.decisions = None, {}, []
        self.history, self.history_asked = None, []

    def open_dispute(self, session_id, user_id, ticket_id):
        if isinstance(self.answer, Exception):
            raise self.answer
        kind = "refund_dispute" if user_id == "t1" else "complaint"
        return {"sessionId": session_id, "tutorId": "t1", "studentId": "s1", "amount": 2500, "disputeKind": kind,
                "disputeTicketId": self.ticket_ids.setdefault(session_id, ticket_id),
                "answerBy": "2999-01-01T00:00:00+00:00" if kind == "complaint" else None}

    def answer_complaint(self, session_id, ticket_id, accept):
        if isinstance(self.answer, Exception):
            raise self.answer
        self.decisions.append((session_id, ticket_id, "accepted" if accept else "rejected", None))
        return {"accepted": accept}

    def refund_history(self, user_ids):
        if isinstance(self.history, Exception):
            raise self.history
        self.history_asked.append(user_ids)
        return [{"userId": user_id, "flagged": False, "recent": []} for user_id in user_ids]

    def resolve_dispute(self, session_id, ticket_id, outcome, refund_amount):
        if isinstance(self.answer, Exception):
            raise self.answer
        self.decisions.append((session_id, ticket_id, outcome, refund_amount))
        return {"outcome": outcome, "refundAmount": refund_amount}


class FakeSessions:
    """Stands in for the sessions service. Records (user ID, ticket ID, tutor only)."""

    def __init__(self):
        self.calls = []
        self.cancelled = []
        self.down = False

    def cancel_upcoming(self, user_id, ticket_id, tutor_only):
        self.calls.append((user_id, ticket_id, tutor_only))
        if self.down:
            raise SessionsUnavailable("down")
        return self.cancelled

    # Holding a student's sessions during an account review. Records (user ID, ticket ID) and user IDs.
    held = released = None

    def hold_upcoming(self, user_id, ticket_id):
        if self.down:
            raise SessionsUnavailable("down")
        self.held = (self.held or []) + [(user_id, ticket_id)]
        return []

    def release_holds(self, user_id):
        if self.down:
            raise SessionsUnavailable("down")
        self.released = (self.released or []) + [user_id]
        return []


class FakeAccounts:
    """Stands in for the users service's review route. Records who was put under review."""

    def __init__(self):
        self.reviewed, self.down = [], False

    def put_under_review(self, user_id):
        if self.down:
            raise AccountsUnavailable("down")
        self.reviewed.append(user_id)


@pytest.fixture
def sessions():
    return FakeSessions()


@pytest.fixture
def accounts():
    return FakeAccounts()


@pytest.fixture
def auth():
    return FakeAuth()


@pytest.fixture
def payments():
    return FakePayments()


@pytest.fixture
def client(dao, auth, sessions, payments, accounts):
    dao.setup_database()
    app = create_app({"TESTING": True, "MODERATION_SHARED_SECRET": SECRET}, dao=dao, auth_client=auth,
                     sessions_client=sessions, payments_client=payments, accounts_client=accounts)
    client = app.test_client()
    client.set_cookie("tutor_session", "signed-session")
    return client


def report(client, **changes):
    response = file_report(client, {**MESSAGE_REPORT, **changes})
    assert response.status_code == 201, response.json
    return response.json


def ticket(client, ticket_id):
    response = client.get(f"/tickets/{ticket_id}")
    assert response.status_code == 200, response.json
    return response.json


def post(client, path, body=None):
    return client.post(path, json=body or {}, headers=CSRF)


# Tickets made from reports (YGPT-104, YGPT-105)

def test_report_opens_a_ticket_for_its_college(client):
    filed = report(client)
    opened = ticket(client, filed["ticketId"])
    assert opened["status"] == "open"
    assert opened["level"] == "college"
    assert opened["collegeId"] == "college-1"
    assert opened["reportedUserId"] == "tutor-1"
    assert opened["reportIds"] == [filed["id"]]
    assert opened["reportCount"] == 1
    assert opened["reasons"] == ["harassment"]


def test_more_reports_about_the_same_message_join_its_ticket(client):
    first = report(client)
    second = report(client, reporterId="student-2", reason="spam")
    third = report(client, reporterId="student-3", reason="spam")
    assert first["ticketId"] == second["ticketId"] == third["ticketId"]
    joined = ticket(client, first["ticketId"])
    assert joined["reportCount"] == 3
    assert joined["reasons"] == ["harassment", "spam"]
    assert [r["reporterId"] for r in joined["reports"]] == ["student-1", "student-2", "student-3"]


def test_another_message_gets_its_own_ticket(client):
    assert report(client)["ticketId"] != report(client, targetId="message-2")["ticketId"]


def test_report_with_no_college_goes_to_platform_admins(client, auth):
    filed = report(client, collegeId=None)
    auth.user = PLATFORM_ADMIN
    assert ticket(client, filed["ticketId"])["level"] == "platform"


def test_reports_arriving_together_still_share_a_ticket(client, dao, monkeypatch):
    first = report(client)
    real = dao.get_active_ticket
    calls = []

    def miss_first_time(*args):
        calls.append(args)
        return None if len(calls) == 1 else real(*args)

    monkeypatch.setattr(dao, "get_active_ticket", miss_first_time)
    second = report(client, reporterId="student-2")
    assert second["ticketId"] == first["ticketId"]
    assert dao.tickets.count_documents({}) == 1


def test_closed_ticket_is_not_reused(client):
    first = report(client)
    post(client, f"/tickets/{first['ticketId']}/status", {"status": "dismissed"})
    again = report(client)
    assert again["ticketId"] != first["ticketId"]


# Who sees which tickets (YGPT-106)

def listed(client, query=""):
    response = client.get("/tickets" + query)
    assert response.status_code == 200, response.json
    return [t["targetId"] for t in response.json["tickets"]]


def test_college_admin_sees_only_their_college(client, auth):
    report(client, targetId="mine")
    report(client, targetId="theirs", collegeId="college-2")
    report(client, targetId="nobody", collegeId=None)
    assert listed(client) == ["mine"]
    auth.user = OTHER_ADMIN
    assert listed(client) == ["theirs"]


def test_platform_admin_sees_every_ticket_but_only_changes_platform_ones(client, auth):
    with_college = report(client, targetId="college-ticket")
    escalated = report(client, targetId="escalated")
    report(client, targetId="nobody", collegeId=None)
    post(client, f"/tickets/{escalated['ticketId']}/escalate")

    auth.user = PLATFORM_ADMIN
    assert sorted(listed(client)) == ["college-ticket", "escalated", "nobody"]
    path = f"/tickets/{with_college['ticketId']}"
    assert client.get(path).json["canAct"] is False
    for action in ("notes", "status", "escalate"):
        response = post(client, f"{path}/{action}", {"note": "x", "status": "resolved"})
        assert response.status_code == 403
        assert "with the college's admins" in response.json["error"]


def test_list_can_filter_by_status(client):
    keep = report(client, targetId="kept")
    done = report(client, targetId="done")
    post(client, f"/tickets/{done['ticketId']}/status", {"status": "resolved"})
    post(client, f"/tickets/{keep['ticketId']}/status", {"status": "in_progress"})
    assert listed(client, "?status=resolved") == ["done"]
    assert listed(client, "?status=in_progress") == ["kept"]
    assert client.get("/tickets?status=closed").status_code == 400


def test_ticket_detail_has_reports_with_message_copies(client):
    filed = report(client)
    detail = ticket(client, filed["ticketId"])
    assert detail["reports"][0]["content"] == MESSAGE_REPORT["content"]
    assert detail["canAct"] is True


# The reported user's history (YGPT-112)

def test_ticket_shows_other_tickets_about_the_same_user(client):
    old = report(client, targetId="old", reason="spam")
    post(client, f"/tickets/{old['ticketId']}/status", {"status": "resolved", "action": "suspend", "note": "private"})
    report(client, targetId="someone-else", reportedUserId="tutor-2")
    current = report(client, targetId="new")

    history = ticket(client, current["ticketId"])["history"]
    assert [entry["id"] for entry in history] == [old["ticketId"]]
    assert (history[0]["status"], history[0]["reasons"], history[0]["reportCount"]) == ("resolved", ["spam"], 1)
    assert history[0]["resolution"]["suspendedUser"] is True
    assert "notes" not in history[0] and "reports" not in history[0]
    # It works both ways, newest first.
    newest = report(client, targetId="newest")
    assert [entry["id"] for entry in ticket(client, old["ticketId"])["history"]] == [newest["ticketId"], current["ticketId"]]


def test_history_is_empty_for_a_first_ticket(client):
    filed = report(client)
    report(client, reporterId="student-2")  # joins the same ticket
    assert ticket(client, filed["ticketId"])["history"] == []


def test_college_admins_only_see_history_from_their_college(client, auth):
    mine = report(client, targetId="mine")
    theirs = report(client, targetId="theirs", collegeId="college-2")
    nobody = report(client, targetId="nobody", collegeId=None)
    assert ticket(client, mine["ticketId"])["history"] == []
    auth.user = PLATFORM_ADMIN
    assert {entry["id"] for entry in ticket(client, mine["ticketId"])["history"]} == {theirs["ticketId"], nobody["ticketId"]}


def test_other_colleges_tickets_are_hidden(client, auth):
    filed = report(client)
    auth.user = OTHER_ADMIN
    assert client.get(f"/tickets/{filed['ticketId']}").status_code == 404
    assert post(client, f"/tickets/{filed['ticketId']}/notes", {"note": "hi"}).status_code == 404


@pytest.mark.parametrize("user", [STUDENT, {**COLLEGE_ADMIN, "college_id": None}])
def test_non_admins_are_refused(client, auth, user):
    filed = report(client)
    auth.user = user
    assert client.get("/tickets").status_code == 403
    assert client.get(f"/tickets/{filed['ticketId']}").status_code == 403
    assert post(client, f"/tickets/{filed['ticketId']}/status", {"status": "dismissed"}).status_code == 403


def test_signed_out_is_401(client):
    client.delete_cookie("tutor_session")
    assert client.get("/tickets").status_code == 401


def test_changes_need_a_csrf_token(client):
    filed = report(client)
    assert client.post(f"/tickets/{filed['ticketId']}/notes", json={"note": "hi"}).status_code == 400
    assert ticket(client, filed["ticketId"])["notes"] == []


def test_summary_counts_active_tickets_per_college(client, auth):
    report(client, targetId="a")
    escalated = report(client, targetId="b")
    done = report(client, targetId="c")
    report(client, targetId="d", collegeId="college-2")
    report(client, targetId="e", collegeId=None)
    post(client, f"/tickets/{escalated['ticketId']}/escalate")
    post(client, f"/tickets/{done['ticketId']}/status", {"status": "resolved"})

    auth.user = PLATFORM_ADMIN
    response = client.get("/tickets/summary")
    assert response.status_code == 200
    assert response.json == {
        "colleges": {"college-1": {"open": 2, "escalated": 1}, "college-2": {"open": 1, "escalated": 0}},
        "noCollege": 1,
    }
    auth.user = COLLEGE_ADMIN
    assert client.get("/tickets/summary").status_code == 403


# Notes and statuses (YGPT-107)

def test_admin_adds_internal_notes(client):
    filed = report(client)
    response = post(client, f"/tickets/{filed['ticketId']}/notes", {"note": "  Spoke to the tutor.  "})
    assert response.status_code == 201
    note = response.json["notes"][0]
    assert note["text"] == "Spoke to the tutor."
    assert (note["authorId"], note["authorUsername"]) == ("a1", "admin1")


@pytest.mark.parametrize("body, error", [({}, "note is required"), ({"note": "   "}, "note is required"),
                                         ({"note": 5}, "must be a string"), ({"note": "x" * 2001}, "2000")])
def test_invalid_notes_are_rejected(client, body, error):
    filed = report(client)
    response = post(client, f"/tickets/{filed['ticketId']}/notes", body)
    assert response.status_code == 400
    assert error in response.json["error"]


def test_ticket_moves_to_in_progress_then_resolved(client, dao):
    filed = report(client)
    second = report(client, reporterId="student-2")
    path = f"/tickets/{filed['ticketId']}/status"

    assert post(client, path, {"status": "in_progress"}).json["status"] == "in_progress"
    resolved = post(client, path, {"status": "resolved", "note": "Warned the tutor."})
    assert resolved.status_code == 200
    assert resolved.json["status"] == "resolved"
    assert resolved.json["resolution"]["byId"] == "a1"
    assert resolved.json["resolution"]["suspendedUser"] is False
    assert resolved.json["notes"][-1]["text"] == "Warned the tutor."
    for report_id in (filed["id"], second["id"]):
        assert dao.get_report(report_id).status.value == "closed"


def test_closed_reports_can_be_reported_again(client):
    filed = report(client)
    post(client, f"/tickets/{filed['ticketId']}/status", {"status": "dismissed"})
    assert file_report(client, MESSAGE_REPORT).status_code == 201


def test_finished_tickets_cannot_change(client):
    filed = report(client)
    path = f"/tickets/{filed['ticketId']}"
    post(client, path + "/status", {"status": "dismissed"})
    assert post(client, path + "/status", {"status": "resolved"}).status_code == 409
    assert post(client, path + "/notes", {"note": "late"}).status_code == 409
    assert post(client, path + "/escalate").status_code == 409


@pytest.mark.parametrize("body", [{}, {"status": "open"}, {"status": "closed"}, {"status": "in_progress", "x": 1}])
def test_invalid_status_changes_are_rejected(client, body):
    filed = report(client)
    path = f"/tickets/{filed['ticketId']}/status"
    if body.get("x"):
        post(client, path, {"status": "in_progress"})  # already in progress
    assert post(client, path, body).status_code == 400


# Suspending the reported user

def test_resolving_can_suspend_the_reported_user(client, auth):
    filed = report(client)
    response = post(client, f"/tickets/{filed['ticketId']}/status", {"status": "resolved", "action": "suspend"})
    assert response.status_code == 200
    assert response.json["resolution"]["suspendedUser"] is True
    assert auth.changes == [("tutor-1", "suspend")]


def test_only_resolving_can_suspend(client, auth):
    filed = report(client)
    response = post(client, f"/tickets/{filed['ticketId']}/status", {"status": "dismissed", "action": "suspend"})
    assert response.status_code == 400
    assert auth.changes == []


@pytest.mark.parametrize("reply, status", [((403, {"error": "College administrators cannot be suspended here."}), 403),
                                           ((404, {"error": "User not found."}), 404),
                                           ((503, {}), 502)])
def test_failed_suspension_leaves_the_ticket_open(client, auth, reply, status):
    auth.change_reply = reply
    filed = report(client)
    response = post(client, f"/tickets/{filed['ticketId']}/status", {"status": "resolved", "action": "suspend"})
    assert response.status_code == status
    assert response.json["error"].startswith("Ticket not changed")
    assert ticket(client, filed["ticketId"])["status"] == "open"


# Escalation (YGPT-108)

def test_college_admin_escalates_to_platform_admins(client, auth):
    filed = report(client)
    path = f"/tickets/{filed['ticketId']}"
    response = post(client, path + "/escalate", {"note": "Repeat offender across colleges."})
    assert response.status_code == 200
    assert response.json["level"] == "platform"
    assert response.json["escalatedAt"]
    assert response.json["notes"][0]["text"] == "Repeat offender across colleges."

    # The college can still see it, but it is now with platform admins.
    assert ticket(client, filed["ticketId"])["canAct"] is False
    assert post(client, path + "/status", {"status": "resolved"}).status_code == 403
    assert post(client, path + "/notes", {"note": "more"}).status_code == 403

    auth.user = PLATFORM_ADMIN
    assert ticket(client, filed["ticketId"])["canAct"] is True
    assert post(client, path + "/notes", {"note": "Looking at it."}).status_code == 201
    assert post(client, path + "/status", {"status": "resolved"}).status_code == 200


def test_platform_tickets_cannot_be_escalated(client, auth):
    filed = report(client, collegeId=None)
    auth.user = PLATFORM_ADMIN
    assert post(client, f"/tickets/{filed['ticketId']}/escalate").status_code == 400


def test_filing_returns_the_ticket_id(client):
    assert report(client)["ticketId"]
