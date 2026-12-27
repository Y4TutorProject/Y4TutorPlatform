from abc import ABC, abstractmethod
from dataclasses import dataclass

class InvalidWebhook(Exception):
    """The webhook did not come from the provider, or could not be read."""

class ProviderError(Exception):
    """The provider could not be reached or refused the request."""

class PayoutRefused(ProviderError):
    """The provider answered, but would not send the money."""

@dataclass
class PaymentEvent:
    """A provider's webhook event in our own format.

    type is payment.succeeded, chargeback.opened, chargeback.closed or ignored.
    """
    id: str
    type: str
    session_id: str | None = None
    provider_payment_id: str | None = None
    chargeback_id: str | None = None
    amount: int | None = None
    reason: str | None = None
    won: bool | None = None  # for chargeback.closed

class PaymentProvider(ABC):
    name: str

    @abstractmethod
    def create_checkout(self, payment, success_url, cancel_url) -> str:
        """Return the address of a page where the student pays. Raises ProviderError.

        Asking again for the same payment and checkoutAttempt must not make a second checkout.
        """

    @abstractmethod
    def refund(self, provider_payment_id, amount=None) -> None:
        """Refund a payment, in full unless `amount` in cents is given. Raises ProviderError.

        Asking again for the same refund must not refund twice.
        """

    @abstractmethod
    def card_fee(self, provider_payment_id) -> tuple:
        """(fee in cents, when the money can be used) for a payment. Raises ProviderError."""

    @abstractmethod
    def create_account(self, tutor_id, name, email) -> str:
        """Create the account a tutor is paid through and return its ID. Raises ProviderError.

        Asking again for the same tutor must not make a second account.
        """

    @abstractmethod
    def account_link(self, account_id, return_url) -> str:
        """Return the address of a page where the tutor gives their details. Raises ProviderError."""

    @abstractmethod
    def account_ready(self, account_id) -> bool:
        """Whether the account can be paid. Raises ProviderError."""

    @abstractmethod
    def send_payout(self, payout, account_id) -> str:
        """Send a tutor's money and return the transfer's ID. Raises ProviderError.

        Asking again for the same payout must not send it twice.
        """

    @abstractmethod
    def read_webhook(self, body, headers) -> PaymentEvent:
        """Check the webhook is genuine and return its event, or raise InvalidWebhook."""
