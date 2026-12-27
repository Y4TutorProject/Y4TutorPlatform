"""Accounts saved with older preference shapes must still load, or nobody can sign in."""
import mongomock
import pytest

from users_svc.Objects.User import User
from users_svc.credentials import hash_password
from users_svc.users_dao.MongoUsersDAO import MongoUsersDAO
from users_svc.users_svc import UsersService

SCORES = {"visual": 8, "auditory": 3, "reading_writing": 7, "kinesthetic": 6}
OLDEST = {"visual": 8, "auditory": 3, "verbal": 7, "kinesthetic": 6, "logical": 9}
TEACHING = {"visual": 1, "auditory": 2, "reading_writing": 3, "kinesthetic": 4}
ZERO = dict.fromkeys(SCORES, 0)
NEW = {"styles": SCORES, "availability": "evening", "location": "online", "budget": None}


@pytest.fixture
def dao(monkeypatch):
    monkeypatch.setattr("users_svc.users_dao.MongoUsersDAO.MongoClient", mongomock.MongoClient)
    return MongoUsersDAO(uri="mongodb://localhost")


def store(dao, **fields):
    """Insert an account holding only the given preference fields."""
    document = dao._to_document(User("student", hash_password("password-123"), "student@example.com"))
    for key in [key for key in document if "preferences" in key]:
        del document[key]
    dao.collection.insert_one({**document, **fields})
    return document["id"]


@pytest.mark.parametrize("fields, learning, teaching", [
    ({"preferences": SCORES}, SCORES, ZERO),
    ({"preferences": OLDEST}, SCORES, ZERO),
    ({"preferences": {**OLDEST, "reading_writing": 4}}, {**SCORES, "reading_writing": 4}, ZERO),
    ({"preferences": SCORES, "teaching_preferences": TEACHING}, SCORES, TEACHING),
    ({"preferences": {"learning": SCORES, "teaching": TEACHING}}, SCORES, TEACHING),
    ({"preferences": {"learning": NEW}}, SCORES, ZERO),
    ({"preferences": None}, ZERO, ZERO),
    ({}, ZERO, ZERO),
])
def test_every_stored_shape_signs_in_and_keeps_its_scores(dao, fields, learning, teaching):
    user_id = store(dao, **fields)
    user = UsersService(dao).log_in("student@example.com", "password-123")
    preferences = user.to_public_dict()["preferences"]
    assert preferences["learning"]["styles"] == learning
    assert preferences["teaching"]["styles"] == teaching
    # Reading leaves the stored account alone; saving it writes the current shape.
    assert dao.collection.find_one({"id": user_id}).get("preferences") == fields.get("preferences")
    dao.update_user(user)
    assert dao.collection.find_one({"id": user_id})["preferences"] == preferences
    assert dao.get_user(user_id).to_public_dict() == user.to_public_dict()


def test_availability_and_location_are_kept(dao):
    user = dao.get_user(store(dao, preferences={"learning": NEW, "teaching": NEW}))
    assert user.to_public_dict()["preferences"] == {"learning": NEW, "teaching": NEW}


@pytest.mark.parametrize("fields, completed", [
    ({}, True), ({"preferences_completed": True}, True), ({"preferences_completed": False}, False),
    ({"preferences_completed": False, "learning_preferences_completed": True}, True),
])
def test_old_completed_flag_is_kept(dao, fields, completed):
    assert dao.get_user(store(dao, **fields)).learning_preferences_completed is completed
