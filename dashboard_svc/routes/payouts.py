from flask import Blueprint, abort, g

from ..sessions_client import payments_request
from ..users_client import login_required
from .sessions import _call, _json_body
from .tutor import is_tutor

bp = Blueprint("payouts", __name__)


@bp.before_request
@login_required
def tutors_only():
    if not is_tutor(g.user):
        abort(403, "Only tutors have payouts")


@bp.get("/payouts/mine")
def my_payouts():
    return _call(payments_request, "/payouts/summary", {"tutorId": g.user["id"]})


@bp.post("/payouts/setup")
def set_up_payouts():
    """Returns the address of Stripe's page for the tutor's details."""
    return _call(payments_request, "/payouts/account-link",
                 {"tutorId": g.user["id"], "name": g.user["username"], "email": g.user["email"]})


@bp.post("/payouts")
def take_money_out():
    return _call(payments_request, "/payouts", {"tutorId": g.user["id"], "amount": _json_body().get("amount")})


@bp.post("/payouts/test-automatic")
def automatic_payout_now():
    """Test button. The payments service refuses this unless DEV_MODE is on."""
    return _call(payments_request, "/test/automatic-payout", {"tutorId": g.user["id"]})
