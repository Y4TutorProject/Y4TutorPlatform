import json
from datetime import datetime

import stripe
from payments_svc.providers.PaymentProvider import InvalidWebhook, PaymentEvent, PaymentProvider, ProviderError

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
                    "product_data": {"name": "Tutoring session"},
                },
            }],
            "metadata": metadata,
            # The transfer group links this charge to the tutor's payout later.
            "payment_intent_data": {"metadata": metadata, "transfer_group": payment["sessionId"]},
            "expires_at": int(datetime.fromisoformat(payment["checkoutExpiresAt"]).timestamp()),
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        key = f"checkout-{payment['sessionId']}-{payment['checkoutAttempt']}"
        try:
            return self.client.v1.checkout.sessions.create(params=params, options={"idempotency_key": key}).url
        except stripe.StripeError as error:
            raise ProviderError(type(error).__name__) from error

    def refund(self, provider_payment_id):
        try:
            self.client.v1.refunds.create(
                params={"payment_intent": provider_payment_id},
                options={"idempotency_key": f"refund-{provider_payment_id}"},
            )
        except stripe.StripeError as error:
            if error.code != "charge_already_refunded":
                raise ProviderError(type(error).__name__) from error

    def read_webhook(self, body, headers):
        try:
            stripe.Webhook.construct_event(
                body, headers.get("Stripe-Signature", ""), self.webhook_secret,
            )
        except (ValueError, stripe.SignatureVerificationError) as error:
            raise InvalidWebhook() from error
        event = json.loads(body)
        checkout = event["data"]["object"]
        if event["type"] != "checkout.session.completed" or checkout.get("payment_status") != "paid":
            return PaymentEvent(id=event["id"], type="ignored")
        return PaymentEvent(
            id=event["id"],
            type="payment.succeeded",
            session_id=(checkout.get("metadata") or {}).get("sessionId"),
            provider_payment_id=checkout.get("payment_intent"),
        )
