"""How much a tutor is paid, and when. The rules are in docs/architecture/payments.md."""
from datetime import datetime, timezone

# Stripe Connect prices for Ireland in cents, with 23% VAT. Stripe bills these to the platform.
ACCOUNT_FEE = 246  # €2.00 for each tutor paid in a month
MIN_PAYOUT = 100
PAYOUT_DAY = 15


def payout_fee(amount):
    """0.25% + €0.10 for each payout, with VAT, rounded up to a cent."""
    return -(-(amount * 25 + 100_000) * 123 // 1_000_000)


def work_out_payout(payments, account_fee, automatic):
    """Take Stripe's charges off, then split what is left between the platform and the tutor.

    The payout fee is one of those charges for the monthly payout. A tutor who takes money
    out early pays it from their own share.
    """
    # A partial refund after a dispute leaves less to split.
    kept = [payment["amount"] - payment.get("refundedAmount", 0) for payment in payments]
    charged = sum(kept)
    card_fees = sum(payment["cardFee"] for payment in payments)
    weighted = sum(amount * payment["platformPercent"] for amount, payment in zip(kept, payments))

    def share(left):
        return (left * weighted + 50 * charged) // (100 * charged) if left > 0 and charged > 0 else 0

    left = charged - card_fees - account_fee
    fee = payout_fee(max(left - share(left), 0))
    if automatic:
        left -= fee
    platform_share = share(left)
    return {
        "sessions": len(payments), "charged": charged, "cardFees": card_fees, "accountFee": account_fee,
        "payoutFee": fee, "platformShare": platform_share,
        "amount": left - platform_share - (0 if automatic else fee),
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
