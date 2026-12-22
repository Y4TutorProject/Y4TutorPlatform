import mongomock
import pytest

from users_svc.Objects.User import User
from users_svc.users_dao.MongoUsersDAO import MongoUsersDAO
from users_svc.users_svc import UsersService


@pytest.fixture
def dao(monkeypatch):
    monkeypatch.setattr(
        "users_svc.users_dao.MongoUsersDAO.MongoClient", mongomock.MongoClient,
    )
    return MongoUsersDAO(uri="mongodb://localhost")


def test_budget_round_trips_and_can_be_cleared(dao):
    user = User(
        "student", "hash", "student@example.com",
        learning_preferences={"budget": 25.5},
        teaching_preferences={"budget": 40},
    )
    dao.add_user(user)

    updated = UsersService(dao).set_budget(user.id, "teaching", 0)
    assert updated.preferences["teaching"].budget == 0
    loaded = dao.get_user(user.id)
    assert loaded.preferences["learning"].budget == 25.5
    assert loaded.preferences["teaching"].budget == 0

    UsersService(dao).set_budget(user.id, "learning", None)
    assert dao.get_user(user.id).preferences["learning"].budget is None


@pytest.mark.parametrize("budget", [-1, True, "25", float("inf"), float("nan")])
def test_invalid_budget_is_rejected_without_changing_current_value(budget):
    user = User("student", "hash", "student@example.com", learning_preferences={"budget": 10})

    with pytest.raises(ValueError):
        user.set_budget("learning", budget)

    assert user.preferences["learning"].budget == 10


def test_legacy_flat_preferences_keep_the_budget(dao):
    user = User("student", "hash", "student@example.com")
    document = dao._to_document(user)
    document["preferences"] = {
        "visual": 8, "auditory": 3, "reading_writing": 7,
        "kinesthetic": 6, "budget": 35,
    }
    dao.collection.insert_one(document)

    loaded = dao.get_user(user.id)

    assert loaded.to_public_dict()["preferences"]["learning"]["budget"] == 35
