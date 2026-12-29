"""Send signed user context to the student-request service."""

import hashlib
import hmac
import json
import time
import uuid
from urllib.parse import unquote

import requests
from flask import current_app, g


def student_requests_request(method, path, payload=None, tutor_modules=()):
    secret = current_app.config.get("DASHBOARD_SHARED_SECRET")
    if not isinstance(secret, str) or not secret:
        raise ValueError("DASHBOARD_SHARED_SECRET is required.")
    context = json.dumps({
        "user_id": g.user["id"],
        "college_id": g.user["college_id"],
        "roles": g.user.get("roles", []),
        "tutor_modules": list(tutor_modules),
        "issued_at": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, separators=(",", ":"), ensure_ascii=True)
    body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode()
    message = b"\n".join([method.encode(), unquote(path).encode(), context.encode(), body])
    signature = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return requests.request(
        method,
        current_app.config["STUDENT_REQUEST_API_URL"].rstrip("/") + path,
        data=body if payload is not None else None,
        headers={
            "Content-Type": "application/json",
            "X-Request-Context": context,
            "X-Dashboard-Signature": signature,
        },
        timeout=5,
        allow_redirects=False,
    )
