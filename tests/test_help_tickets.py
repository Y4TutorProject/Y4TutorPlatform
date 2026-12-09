import pytest

from moderation_svc import help_tickets
from test_moderation_svc import dao  # noqa: F401
from test_moderation_tickets import (  # noqa: F401
    COLLEGE_ADMIN, OTHER_ADMIN, PLATFORM_ADMIN, STUDENT, auth, client, post, sessions,
)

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
