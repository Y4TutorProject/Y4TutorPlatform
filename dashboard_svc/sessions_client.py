import hashlib
import hmac
import json

import requests
from flask import current_app


def sessions_request(method, path, payload=None):
    """Send a dashboard-signed request to the sessions service."""
    return _signed_request("SESSIONS_API_URL", method, path, payload)


def payments_request(path, payload):
    """POST a dashboard-signed request to the payments service."""
    return _signed_request("PAYMENTS_API_URL", "POST", path, payload)


def reviews_request(method, path, payload=None):
    """Send a dashboard-signed request to the reviews service."""
    return _signed_request("REVIEWS_API_URL", method, path, payload)


def _signed_request(base_url_key, method, path, payload):
    body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(
        current_app.config["DASHBOARD_SHARED_SECRET"].encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()
    return requests.request(
        method,
        current_app.config[base_url_key].rstrip("/") + path,
        data=body if payload is not None else None,
        headers={
            "Content-Type": "application/json",
            "X-Dashboard-Signature": signature,
        },
        timeout=15 if base_url_key == "PAYMENTS_API_URL" else 5,  # a checkout waits for Stripe
    )
