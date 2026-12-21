from abc import ABC, abstractmethod
from dataclasses import dataclass

class InvalidWebhook(Exception):
    """The webhook did not come from the provider, or could not be read."""

@dataclass
class PaymentEvent:
    """A provider's webhook event in our own format."""
    id: str
    type: str

class PaymentProvider(ABC):
    name: str

    @abstractmethod
    def read_webhook(self, body, headers) -> PaymentEvent:
        """Check the webhook is genuine and return its event, or raise InvalidWebhook."""
