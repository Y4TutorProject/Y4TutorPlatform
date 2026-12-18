import stripe
from payments_svc.providers.PaymentProvider import PaymentProvider, PaymentEvent, InvalidWebhook

EVENT_TYPES = {
    "payment_intent.succeeded": "payment.succeeded",
    "payment_intent.payment_failed": "payment.failed",
}

class StripeProvider(PaymentProvider):
    name = "stripe"

    def __init__(self, secret_key, webhook_secret):
        if not secret_key or not webhook_secret:
            raise RuntimeError("STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET must be set")
        if secret_key.startswith(("sk_live_", "rk_live_")):
            raise RuntimeError("Use a Stripe test key, not a live one")
        self.client = stripe.StripeClient(secret_key)
        self.webhook_secret = webhook_secret

    def read_webhook(self, body, headers):
        try:
            event = stripe.Webhook.construct_event(
                body, headers.get("Stripe-Signature", ""), self.webhook_secret,
            )
        except (ValueError, stripe.SignatureVerificationError) as error:
            raise InvalidWebhook() from error
        return PaymentEvent(id=event.id, type=EVENT_TYPES.get(event.type, "ignored"))
