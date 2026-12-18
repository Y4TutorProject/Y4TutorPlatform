from abc import ABC, abstractmethod
from dataclasses import dataclass

class InvalidWebhook(Exception):
    """The webhook did not come from the provider, or could not be read."""

class ProviderError(Exception):
    """The provider could not be reached or refused the request."""

@dataclass
class PaymentEvent:
    """A provider's webhook event in our own format."""
    id: str
    type: str
    session_id: str | None = None
    provider_payment_id: str | None = None

class PaymentProvider(ABC):
    name: str

    @abstractmethod
    def create_checkout(self, payment, success_url, cancel_url) -> str:
        """Return the address of a page where the student pays. Raises ProviderError.

        Asking again for the same payment and checkoutAttempt must not make a second checkout.
        """

    @abstractmethod
    def refund(self, provider_payment_id) -> None:
        """Refund a payment in full. Does nothing if it was already refunded. Raises ProviderError."""

    @abstractmethod
    def read_webhook(self, body, headers) -> PaymentEvent:
        """Check the webhook is genuine and return its event, or raise InvalidWebhook."""
