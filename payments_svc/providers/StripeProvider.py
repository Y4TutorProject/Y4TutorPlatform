import json
from datetime import datetime, timezone

import stripe
from payments_svc.providers.PaymentProvider import (
    InvalidWebhook, PaymentEvent, PaymentProvider, PayoutRefused, ProviderError,
)

class StripeProvider(PaymentProvider):
    name = "stripe"

    def __init__(self, secret_key, webhook_secret):
        if not secret_key or not webhook_secret:
            raise RuntimeError("STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET must be set")
        if secret_key.startswith(("sk_live_", "rk_live_")):
            raise RuntimeError("Use a Stripe test key, not a live one")
        self.client = stripe.StripeClient(secret_key)
        self.webhook_secret = webhook_secret

    def create_checkout(self, payment, success_url, cancel_url):
        metadata = {"sessionId": payment["sessionId"]}
        params = {
            "mode": "payment",
            "allowed_payment_method_types": ["card"],
            "line_items": [{
                "quantity": 1,
                "price_data": {
                    "currency": "eur",
                    "unit_amount": payment["amount"],
                    "product_data": {"name": {"tip": "Tip for your tutor", "reprice": "Rescheduled tutoring session (your first payment is refunded)"}
                                     .get(payment.get("kind"), "Tutoring session")},
                },
            }],
            "metadata": metadata,
            "payment_intent_data": {"metadata": metadata},
            "expires_at": int(datetime.fromisoformat(payment["checkoutExpiresAt"]).timestamp()),
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        key = f"checkout-{payment['sessionId']}-{payment['checkoutAttempt']}"
        try:
            return self.client.v1.checkout.sessions.create(params=params, options={"idempotency_key": key}).url
        except stripe.StripeError as error:
            raise ProviderError(type(error).__name__) from error

    def refund(self, provider_payment_id, amount=None):
        params, key = {"payment_intent": provider_payment_id}, f"refund-{provider_payment_id}"
        if amount is not None:
            params["amount"], key = amount, f"{key}-{amount}"
        try:
            self.client.v1.refunds.create(params=params, options={"idempotency_key": key})
        except stripe.StripeError as error:
            if error.code != "charge_already_refunded":
                raise ProviderError(type(error).__name__) from error

    def card_fee(self, provider_payment_id):
        try:
            payment = self.client.v1.payment_intents.retrieve(
                provider_payment_id, params={"expand": ["latest_charge.balance_transaction"]})
        except stripe.StripeError as error:
            raise ProviderError(type(error).__name__) from error
        balance = payment.latest_charge and payment.latest_charge.balance_transaction
        if not balance:
            raise ProviderError("the fee is not known yet")
        return balance.fee, datetime.fromtimestamp(balance.available_on, timezone.utc)

    def create_account(self, tutor_id, name, email):
        # A recipient account can only be paid. Stripe collects the tutor's details and bank account.
        try:
            return self.client.v2.core.accounts.create({
                "contact_email": email,
                "display_name": name,
                "dashboard": "express",
                "identity": {"country": "ie", "entity_type": "individual"},
                "configuration": {"recipient": {"capabilities": {"stripe_balance": {
                    "stripe_transfers": {"requested": True}}}}},
                "defaults": {"currency": "eur", "responsibilities": {
                    "fees_collector": "application", "losses_collector": "application"}},
                "metadata": {"tutorId": tutor_id},
            }, options={"idempotency_key": f"account-{tutor_id}"}).id
        except stripe.StripeError as error:
            raise ProviderError(type(error).__name__) from error

    def account_link(self, account_id, return_url):
        try:
            return self.client.v2.core.account_links.create({"account": account_id, "use_case": {
                "type": "account_onboarding",
                "account_onboarding": {"refresh_url": return_url, "return_url": return_url},
            }}).url
        except stripe.StripeError as error:
            raise ProviderError(type(error).__name__) from error

    def account_ready(self, account_id):
        try:
            account = self.client.v2.core.accounts.retrieve(account_id, {"include": ["configuration.recipient"]})
        except stripe.StripeError as error:
            raise ProviderError(type(error).__name__) from error
        balance = account.configuration.recipient.capabilities.stripe_balance
        # Without working payouts, money sent to the account would not reach the tutor's bank.
        return all(item is not None and item.status == "active" for item in (balance.stripe_transfers, balance.payouts))

    def send_payout(self, payout, account_id):
        """Stripe then pays the tutor's bank on its daily schedule."""
        try:
            # Idempotency keys expire, so first look for a transfer already made for this payout.
            sent = self.client.v1.transfers.list(params={"transfer_group": payout["id"], "limit": 1}).data
            if sent:
                return sent[0].id
            return self.client.v1.transfers.create(
                params={"amount": payout["amount"], "currency": "eur", "destination": account_id,
                        "transfer_group": payout["id"], "metadata": {"payoutId": payout["id"]}},
                # Stripe repeats a refusal for the same key, so each refusal changes it.
                options={"idempotency_key": f"payout-{payout['id']}-{payout['attempt']}"},
            ).id
        except stripe.InvalidRequestError as error:
            raise PayoutRefused(error.code or type(error).__name__) from error
        except stripe.StripeError as error:
            raise ProviderError(type(error).__name__) from error

    @staticmethod
    def _chargeback(event):
        dispute = event["data"]["object"]
        common = {"id": event["id"], "chargeback_id": dispute["id"], "provider_payment_id": dispute.get("payment_intent"),
                  "amount": dispute.get("amount"), "reason": dispute.get("reason")}
        if event["type"] == "charge.dispute.created":
            return PaymentEvent(type="chargeback.opened", **common)
        # warning_closed is an inquiry the bank dropped, so the money stays.
        return PaymentEvent(type="chargeback.closed", won=dispute.get("status") in ("won", "warning_closed"), **common)

    def read_webhook(self, body, headers):
        try:
            stripe.Webhook.construct_event(
                body, headers.get("Stripe-Signature", ""), self.webhook_secret,
            )
        except (ValueError, stripe.SignatureVerificationError) as error:
            raise InvalidWebhook() from error
        event = json.loads(body)
        if event["type"] in ("charge.dispute.created", "charge.dispute.closed"):
            return self._chargeback(event)
        checkout = event["data"]["object"]
        if event["type"] != "checkout.session.completed" or checkout.get("payment_status") != "paid":
            return PaymentEvent(id=event["id"], type="ignored")
        return PaymentEvent(
            id=event["id"],
            type="payment.succeeded",
            session_id=(checkout.get("metadata") or {}).get("sessionId"),
            provider_payment_id=checkout.get("payment_intent"),
        )
