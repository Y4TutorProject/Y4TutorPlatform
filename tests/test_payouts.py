from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Obj

import pytest
import stripe

from payments_svc import payouts, worker
from payments_svc.payout_policy import last_payout_day, next_payout_day, payout_fee, work_out_payout
from payments_svc.payouts import start_monthly_payouts, start_payout
from payments_svc.providers.PaymentProvider import PayoutRefused, ProviderError
from payments_svc.providers.StripeProvider import StripeProvider
from tests.test_payments_svc import FakeProvider, client, dao, dashboard_post  # noqa: F401 (fixtures)

DAY = timedelta(days=1)
NOW = datetime(2027, 1, 20, 12, tzinfo=timezone.utc)


class PayoutProvider(FakeProvider):
    def __init__(self):
        super().__init__()
        self.accounts, self.sent, self.ready, self.error = [], [], True, None

    def _check(self):
        if self.error:
            raise self.error

    def create_account(self, tutor_id, name, email):
        self._check()
        self.accounts.append((tutor_id, name, email))
        return "acct_1"

    def account_link(self, account_id, return_url):
        self._check()
        return f"https://connect.test/{account_id}?{return_url}"

    def account_ready(self, account_id):
        self._check()
        return self.ready

    def card_fee(self, provider_payment_id):
        self._check()
        return 77, NOW

    def send_payout(self, payout, account_id):
        self._check()
        self.sent.append((payout["amount"], account_id))
        return "tr_1"


@pytest.fixture
def provider():
    return PayoutProvider()


def due(dao, session_id="s1", tutor_id="tutor-1", ready_at=NOW - DAY, **changes):
    when = ready_at.isoformat()
    dao.payments.insert_one({
        "sessionId": session_id, "tutorId": tutor_id, "studentId": "student-1", "amount": 2500, "platformPercent": 15,
        "status": "payout_due", "cardFee": 77, "disputeEndsAt": when, "fundsAvailableAt": when, **changes})


def sign_up(dao, tutor_id="tutor-1", ready=True):
    dao.save_account(tutor_id, f"acct_{tutor_id}")
    dao.save_account_check(tutor_id, ready, NOW - 30 * DAY)


def statuses(dao):
    return {p["sessionId"]: p["status"] for p in dao.payments.find({})}


# Amounts

def test_charges_come_off_before_the_split():
    sessions = [{"amount": 2500, "cardFee": 77, "platformPercent": 15}] * 2
    early = work_out_payout(sessions, 246, automatic=False)
    # 5000 - 154 - 246 = 4600. The platform has 15% and the tutor pays the payout fee.
    assert early == {"sessions": 2, "tips": 0, "charged": 5000, "cardFees": 154, "accountFee": 246,
                     "payoutFee": 25, "platformShare": 690, "owedBack": 0, "amount": 3885}
    monthly = work_out_payout(sessions, 246, automatic=True)
    assert (monthly["payoutFee"], monthly["platformShare"], monthly["amount"]) == (25, 686, 3889)


@pytest.mark.parametrize("automatic", [True, False])
@pytest.mark.parametrize("amount, card_fee, account_fee", [(2500, 77, 0), (2501, 128, 246), (100_000, 1555, 246), (50, 31, 246)])
def test_every_cent_is_accounted_for(automatic, amount, card_fee, account_fee):
    money = work_out_payout([{"amount": amount, "cardFee": card_fee, "platformPercent": 15}], account_fee, automatic)
    assert money["charged"] == sum(money[name] for name in ("cardFees", "accountFee", "payoutFee", "platformShare", "amount"))
    assert money["platformShare"] >= 0


def test_each_session_keeps_the_percentage_it_was_agreed_at():
    sessions = [{"amount": 1000, "cardFee": 0, "platformPercent": percent} for percent in (10, 20)]
    assert work_out_payout(sessions, 0, automatic=False)["platformShare"] == 300


def test_payout_fee_includes_vat():
    assert [payout_fee(amount) for amount in (0, 2000, 10_000)] == [13, 19, 44]


@pytest.mark.parametrize("now, last, following", [
    ((2027, 1, 14), (2026, 12, 15), (2027, 1, 15)),
    ((2027, 1, 15), (2027, 1, 15), (2027, 2, 15)),
    ((2026, 12, 31), (2026, 12, 15), (2027, 1, 15)),
])
def test_payout_days(now, last, following):
    now = datetime(*now, tzinfo=timezone.utc)
    assert (last_payout_day(now).timetuple()[:3], next_payout_day(now).timetuple()[:3]) == (last, following)


# Taking money out early

def test_account_fee_is_taken_once_a_month(dao, provider):
    sign_up(dao)
    fees = []
    for number, now in enumerate([NOW, NOW + DAY, NOW + 30 * DAY]):
        due(dao, f"s{number}")
        fees.append(start_payout(dao, "tutor-1", now)["accountFee"])
        assert worker.send_payouts(dao, provider, now)
    assert fees == [246, 0, 246]
    assert set(statuses(dao).values()) == {"paid_out"}
    assert len(provider.sent) == 3


def test_money_is_only_paid_once(dao, provider):
    sign_up(dao)
    due(dao)
    first = start_payout(dao, "tutor-1", NOW)
    due(dao, "s2")
    assert start_payout(dao, "tutor-1", NOW) is None  # the first is still being sent
    assert worker.send_payouts(dao, provider, NOW) and worker.send_payouts(dao, provider, NOW)
    assert provider.sent == [(first["amount"], "acct_tutor-1")]
    assert statuses(dao) == {"s1": "paid_out", "s2": "payout_due"}
    assert start_payout(dao, "tutor-1", NOW)["sessionIds"] == ["s2"]


@pytest.mark.parametrize("changes", [
    {"status": "held"}, {"status": "disputed"}, {"fundsAvailableAt": (NOW + DAY).isoformat()},
    {"tutorId": "someone-else"}, {"amount": 300},
])
def test_money_that_is_not_ready_stays(dao, changes):
    sign_up(dao)
    due(dao, **changes)
    assert start_payout(dao, "tutor-1", NOW) is None
    assert dao.get_account("tutor-1")["openPayoutId"] is None


def test_a_changed_amount_is_not_paid(dao):
    sign_up(dao)
    due(dao)
    shown = payouts.quote(dao, "tutor-1", NOW)[1]["amount"]
    due(dao, "s2")
    assert start_payout(dao, "tutor-1", NOW, expected=shown) is None
    assert start_payout(dao, "tutor-1", NOW) is not None


def test_a_tutor_must_finish_signing_up(dao):
    due(dao)
    assert start_payout(dao, "tutor-1", NOW) is None
    sign_up(dao, ready=False)
    assert start_payout(dao, "tutor-1", NOW) is None


@pytest.mark.parametrize("error, attempt", [(ProviderError("down"), 1), (PayoutRefused("balance_insufficient"), 2)])
def test_a_failed_payout_is_tried_again(dao, provider, error, attempt):
    sign_up(dao)
    due(dao)
    start_payout(dao, "tutor-1", NOW)
    provider.error = error
    assert worker.send_payouts(dao, provider, NOW) is False
    assert dao.list_pending_payouts()[0]["attempt"] == attempt
    assert statuses(dao) == {"s1": "payout_due"}
    provider.error = None
    assert worker.send_payouts(dao, provider, NOW)
    assert statuses(dao) == {"s1": "paid_out"}


def test_a_lock_left_by_a_restart_is_removed(dao, provider):
    sign_up(dao)
    due(dao)
    assert dao.lock_payouts("tutor-1", "never-saved", NOW)
    worker.send_payouts(dao, provider, NOW + timedelta(minutes=4))
    assert start_payout(dao, "tutor-1", NOW) is None
    worker.send_payouts(dao, provider, NOW + timedelta(minutes=5))
    assert start_payout(dao, "tutor-1", NOW) is not None


# Monthly payouts

def test_the_15th_pays_everyone_who_is_ready(dao, provider):
    for tutor_id in ("tutor-1", "tutor-2", "not-signed-up"):
        due(dao, tutor_id, tutor_id, ready_at=datetime(2027, 1, 14, tzinfo=timezone.utc))
    due(dao, "later", "tutor-2", ready_at=datetime(2027, 1, 15, 1, tzinfo=timezone.utc))
    sign_up(dao), sign_up(dao, "tutor-2")
    start_monthly_payouts(dao, provider, datetime(2027, 1, 14, 23, 59, tzinfo=timezone.utc))
    assert dao.list_pending_payouts() == []
    for _ in range(2):
        assert start_monthly_payouts(dao, provider, datetime(2027, 1, 15, tzinfo=timezone.utc))
        worker.send_payouts(dao, provider, NOW)
    assert statuses(dao) == {"tutor-1": "paid_out", "tutor-2": "paid_out", "not-signed-up": "payout_due", "later": "payout_due"}
    assert all(payout["automatic"] for payout in dao.payouts.find({}))
    # Someone who signs up late is paid what was already due.
    sign_up(dao, "not-signed-up")
    start_monthly_payouts(dao, provider, NOW)
    assert [payout["tutorId"] for payout in dao.list_pending_payouts()] == ["not-signed-up"]


def test_unfinished_accounts_are_checked_once_an_hour(dao, provider, monkeypatch):
    due(dao, ready_at=NOW - 20 * DAY)
    sign_up(dao, ready=False)
    checks = []
    monkeypatch.setattr(provider, "account_ready", lambda account_id: bool(checks.append(account_id)))
    for minutes in (0, 30, 61):
        start_monthly_payouts(dao, provider, NOW + timedelta(minutes=minutes))
    assert len(checks) == 2
    provider.error = None
    monkeypatch.undo()
    start_monthly_payouts(dao, provider, NOW + timedelta(hours=3))
    assert len(dao.list_pending_payouts()) == 1


def test_card_fees_are_saved(dao, provider):
    dao.payments.insert_one({"sessionId": "s1", "status": "held", "providerPaymentId": "pi_1"})
    provider.error = ProviderError("down")
    assert worker.save_card_fees(dao, provider) is False
    provider.error = None
    assert worker.save_card_fees(dao, provider)
    assert dao.payments.find_one({})["cardFee"] == 77
    assert dao.list_missing_card_fees() == []


# API. These use the real time, so the money has been ready since long before it.

LONG_AGO = datetime(2026, 1, 1, tzinfo=timezone.utc)

TUTOR = {"tutorId": "tutor-1", "name": "Tutor", "email": "tutor@example.com"}


def test_a_tutor_signs_up_and_takes_money_out(client, dao, provider):
    due(dao, ready_at=LONG_AGO)
    due(dao, "s2", ready_at=LONG_AGO, fundsAvailableAt="2999-01-01T00:00:00+00:00")
    provider.ready = False
    before = dashboard_post(client, "/payouts/summary", TUTOR).json
    assert (before["account"], before["available"]["sessions"], before["clearing"]) == ("none", 1, 2500)
    for _ in range(2):
        assert dashboard_post(client, "/payouts/account-link", TUTOR).json["url"] == "https://connect.test/acct_1?http://site.test/dashboard"
    assert provider.accounts == [("tutor-1", "Tutor", "tutor@example.com")]
    assert dashboard_post(client, "/payouts/summary", TUTOR).json["account"] == "incomplete"
    provider.ready = True
    summary = dashboard_post(client, "/payouts/summary", TUTOR).json
    assert summary["account"] == "ready"
    amount = summary["available"]["amount"]
    assert dashboard_post(client, "/payouts", {**TUTOR, "amount": amount + 1}).status_code == 409
    assert dashboard_post(client, "/payouts", {**TUTOR, "amount": str(amount)}).status_code == 400
    assert dashboard_post(client, "/payouts", {**TUTOR, "amount": amount}).status_code == 201
    after = dashboard_post(client, "/payouts/summary", TUTOR).json
    assert (after["updating"], after["available"], after["payouts"][0]["status"]) == (True, None, "pending")
    assert "sessionIds" not in after["payouts"][0]


@pytest.mark.parametrize("path", ["/payouts/summary", "/payouts/account-link", "/payouts"])
def test_payout_requests_are_checked(client, path):
    assert dashboard_post(client, path, TUTOR, secret="wrong").status_code == 401
    assert dashboard_post(client, path, {}).status_code == 400


def test_stripe_being_down(client, dao, provider):
    provider.error = ProviderError("down")
    assert dashboard_post(client, "/payouts/account-link", TUTOR).status_code == 502
    sign_up(dao, ready=False)
    assert dashboard_post(client, "/payouts/summary", TUTOR).json["account"] == "incomplete"


def test_automatic_payout_button_is_only_for_development(client, dao):
    due(dao, ready_at=LONG_AGO), sign_up(dao)
    assert dashboard_post(client, "/test/automatic-payout", TUTOR).status_code == 404
    client.application.config["DEV_MODE"] = True
    assert dashboard_post(client, "/test/automatic-payout", TUTOR).status_code == 201
    assert dashboard_post(client, "/test/automatic-payout", TUTOR).status_code == 409


# Stripe

class Recorder:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


PAYOUT = {"id": "p1", "amount": 2000, "attempt": 3}


def stripe_with(**v1):
    provider = StripeProvider("sk_test_key", "whsec_test")
    provider.client = Obj(v1=Obj(**v1))
    return provider


def test_a_transfer_is_not_repeated():
    create = Recorder(Obj(id="tr_new"))
    found = stripe_with(transfers=Obj(list=Recorder(Obj(data=[Obj(id="tr_old")])), create=create))
    assert found.send_payout(PAYOUT, "acct_1") == "tr_old"
    assert create.calls == []
    new = stripe_with(transfers=Obj(list=Recorder(Obj(data=[])), create=create))
    assert new.send_payout(PAYOUT, "acct_1") == "tr_new"
    sent = create.calls[0][1]
    assert (sent["params"]["amount"], sent["params"]["destination"], sent["params"]["transfer_group"]) == (2000, "acct_1", "p1")
    assert sent["options"] == {"idempotency_key": "payout-p1-3"}


@pytest.mark.parametrize("problem, expected", [
    (stripe.InvalidRequestError("no", None, code="balance_insufficient"), PayoutRefused),
    (stripe.APIConnectionError("down"), ProviderError),
])
def test_refusals_are_told_apart_from_failures(problem, expected):
    provider = stripe_with(transfers=Obj(list=Recorder(Obj(data=[])), create=Recorder(problem)))
    with pytest.raises(ProviderError) as error:
        provider.send_payout(PAYOUT, "acct_1")
    assert type(error.value) is expected


def test_reading_a_card_fee():
    balance = Obj(fee=128, available_on=1_800_000_000)
    intents = Recorder(Obj(latest_charge=Obj(balance_transaction=balance)))
    assert stripe_with(payment_intents=Obj(retrieve=intents)).card_fee("pi_1") == (
        128, datetime.fromtimestamp(1_800_000_000, timezone.utc))
    intents.answer = Obj(latest_charge=Obj(balance_transaction=None))
    with pytest.raises(ProviderError):
        stripe_with(payment_intents=Obj(retrieve=intents)).card_fee("pi_1")
