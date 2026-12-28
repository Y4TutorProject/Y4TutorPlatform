"""Start payouts and report on them. worker.py sends the money."""
from datetime import timedelta
from uuid import uuid4

from payments_svc.payout_policy import (
    ACCOUNT_FEE, MIN_PAYOUT, last_payout_day, month_of, next_payout_day, work_out_payout,
)
from payments_svc.providers.PaymentProvider import ProviderError

PAYOUT_FIELDS = ["id", "status", "automatic", "createdAt", "sessions", "tips", "charged", "cardFees", "accountFee",
                 "payoutFee", "platformShare", "owedBack", "amount"]
ACCOUNT_CHECK_TIME = timedelta(hours=1)


def quote(dao, tutor_id, now, automatic=False, due_by=None):
    """(payments, amounts) for what the tutor could be paid now, or (payments, None) if nothing is ready."""
    payments = dao.list_ready_for_payout(tutor_id, due_by or now)
    if not payments:
        return payments, None
    # Stripe charges this once a month for each tutor, so only the month's first payout covers it.
    account_fee = 0 if dao.account_fee_taken(tutor_id, month_of(now)) else ACCOUNT_FEE
    return payments, work_out_payout(payments, account_fee, automatic, dao.outstanding_debt(tutor_id))


def _payable(amounts):
    """Enough to send, or nothing to send because all of it went to what the tutor owed."""
    return amounts is not None and (amounts["amount"] >= MIN_PAYOUT or (amounts["amount"] == 0 and amounts["owedBack"] > 0))


def start_payout(dao, tutor_id, now, automatic=False, due_by=None, expected=None):
    """Record a payout for the worker to send. Returns it, or None if it cannot be made.

    `expected` is the amount the tutor agreed to. The payout is not made if it has changed.
    """
    amounts = quote(dao, tutor_id, now, automatic, due_by)[1]
    if not _payable(amounts):
        return None
    payout_id = str(uuid4())
    if not dao.lock_payouts(tutor_id, payout_id, now):
        return None  # not signed up yet, or another payout is being sent
    # Read again now that no other payout can take the same payments or the month's account fee.
    payments, amounts = quote(dao, tutor_id, now, automatic, due_by)
    if not _payable(amounts) or expected not in (None, amounts["amount"]):
        dao.unlock_payouts(tutor_id, payout_id)
        return None
    payout = dao.save_payout({
        "id": payout_id, "tutorId": tutor_id, "status": "pending", "automatic": automatic,
        "month": month_of(now), "sessionIds": [payment["sessionId"] for payment in payments], "attempt": 1,
        **amounts,
    }, now)
    if payout["amount"] == 0:
        dao.payout_sent(payout, None, now)  # nothing to transfer
        payout = {**payout, "status": "sent"}
    return payout


def check_account(dao, provider, account, now):
    """Whether the tutor's account can be paid, asking the provider until it can."""
    if account["ready"]:
        return True
    ready = provider.account_ready(account["accountId"])
    dao.save_account_check(account["tutorId"], ready, now)
    return ready


def start_monthly_payouts(dao, provider, now):
    """Pay everything that was ready by the last 15th. Late ones are caught up, such as after a tutor signs up."""
    due_by = last_payout_day(now)
    all_done = True
    for tutor_id in dao.list_tutors_to_pay(due_by):
        account = dao.get_account(tutor_id)
        if account is None:
            continue
        if not account["ready"]:
            if dao.account_checked_since(account, now - ACCOUNT_CHECK_TIME):
                continue
            try:
                if not check_account(dao, provider, account, now):
                    continue
            except ProviderError:
                all_done = False
                continue
        start_payout(dao, tutor_id, now, automatic=True, due_by=due_by)
    return all_done


def summary(dao, tutor_id, account, now):
    """What the tutor dashboard shows."""
    due = dao.list_payout_due(tutor_id)
    sending = bool(account and account.get("openPayoutId"))
    ready, amounts = ([], None) if sending else quote(dao, tutor_id, now)
    ready_ids = {payment["sessionId"] for payment in ready}
    return {
        "account": "none" if account is None else "ready" if account["ready"] else "incomplete",
        "available": amounts,
        "minimum": MIN_PAYOUT,
        # Paid for, but Stripe has not released the money yet.
        "owed": dao.outstanding_debt(tutor_id),
        "clearing": 0 if sending else sum(p["amount"] for p in due if p["sessionId"] not in ready_ids),
        "nextAutomatic": next_payout_day(now).isoformat(),
        "updating": sending or any("cardFee" not in payment for payment in due),
        "payouts": [{field: payout.get(field, 0) for field in PAYOUT_FIELDS} for payout in dao.list_payouts(tutor_id)],
    }
