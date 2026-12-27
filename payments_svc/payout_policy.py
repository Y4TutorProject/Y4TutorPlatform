"""How much a tutor is paid, and when. The rules are in docs/architecture/payments.md."""
from datetime import datetime, timezone

# Stripe Connect prices for Ireland in cents, with 23% VAT. Stripe bills these to the platform.
ACCOUNT_FEE = 246  # €2.00 for each tutor paid in a month
MIN_PAYOUT = 100
PAYOUT_DAY = 15


def payout_fee(amount):
    """0.25% + €0.10 for each payout, with VAT, rounded up to a cent."""
    return -(-(amount * 25 + 100_000) * 123 // 1_000_000)


def work_out_payout(payments, account_fee, automatic, owed=0):
    """Take Stripe's charges off, then split what is left between the platform and the tutor.

    The payout fee is one of those charges for the monthly payout. A tutor who takes money
    out early pays it from their own share. Tips are not split: the tutor gets each tip less
    its own card fee. `owed` is what the tutor owes back after lost chargebacks, taken from
    what they would get.
    """
    sessions = [payment for payment in payments if payment.get("kind") != "tip"]
    tips = sum(payment["amount"] for payment in payments if payment.get("kind") == "tip")
    # A partial refund after a dispute leaves less to split.
    kept = [payment["amount"] - payment.get("refundedAmount", 0) for payment in sessions]
    session_total = sum(kept)
    charged = session_total + tips
    card_fees = sum(payment["cardFee"] for payment in payments)
    weighted = sum(amount * payment["platformPercent"] for amount, payment in zip(kept, sessions))

    def share(left):
        return (left * weighted + 50 * session_total) // (100 * session_total) if left > 0 and session_total > 0 else 0

    left = charged - card_fees - account_fee
    session_left = session_total - sum(payment["cardFee"] for payment in sessions) - account_fee
    fee = payout_fee(max(left - share(session_left), 0))
    if automatic:
        left -= fee
        session_left -= fee
    platform_share = share(session_left)
    amount = left - platform_share - (0 if automatic else fee)
    owed_back = min(owed, max(amount, 0))
    return {
        "sessions": len(sessions), "tips": tips, "charged": charged, "cardFees": card_fees, "accountFee": account_fee,
        "payoutFee": fee, "platformShare": platform_share, "owedBack": owed_back, "amount": amount - owed_back,
    }


def month_of(now):
    return now.strftime("%Y-%m")


def last_payout_day(now):
    """The most recent 15th, at 00:00 UTC."""
    year, month = (now.year, now.month) if now.day >= PAYOUT_DAY else (
        (now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12))
    return datetime(year, month, PAYOUT_DAY, tzinfo=timezone.utc)


def next_payout_day(now):
    year, month = (now.year, now.month) if now.day < PAYOUT_DAY else (
        (now.year, now.month + 1) if now.month < 12 else (now.year + 1, 1))
    return datetime(year, month, PAYOUT_DAY, tzinfo=timezone.utc)
