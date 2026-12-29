"""Verify dashboard-authenticated user context."""

import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import current_app, g, jsonify, request
from pymongo.errors import DuplicateKeyError, PyMongoError


def dashboard_user(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        secret = current_app.config.get("DASHBOARD_SHARED_SECRET")
        context = request.headers.get("X-Request-Context", "")
        signature = request.headers.get("X-Dashboard-Signature", "")
        if (
            not isinstance(secret, str) or not secret or not context
            or not re.fullmatch(r"[a-f0-9]{64}", signature)
        ):
            return jsonify(error="Dashboard authentication required."), 401
        message = b"\n".join([
            request.method.encode(),
            request.path.encode(),
            context.encode(),
            request.get_data(cache=True),
        ])
        expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return jsonify(error="Dashboard authentication required."), 401
        try:
            user = json.loads(context)
        except (ValueError, TypeError):
            return jsonify(error="Invalid dashboard context."), 401
        if (
            not isinstance(user, dict)
            or not isinstance(user.get("user_id"), str)
            or not user["user_id"].strip()
            or not isinstance(user.get("college_id"), str)
            or not user["college_id"].strip()
            or not isinstance(user.get("roles"), list)
            or any(not isinstance(role, str) for role in user["roles"])
            or not isinstance(user.get("tutor_modules"), list)
            or any(not isinstance(module, str) or not module.strip()
                   for module in user["tutor_modules"])
            or type(user.get("issued_at")) is not int
            or abs(time.time() - user["issued_at"]) > 300
            or not isinstance(user.get("nonce"), str)
            or not re.fullmatch(r"[a-f0-9]{32}", user["nonce"])
        ):
            return jsonify(error="Invalid dashboard context."), 401
        try:
            current_app.extensions["requests_dao"].register_auth_nonce(
                user["nonce"], datetime.now(timezone.utc) + timedelta(minutes=11)
            )
        except DuplicateKeyError:
            return jsonify(error="Dashboard request already used."), 401
        except PyMongoError:
            current_app.logger.exception("Unable to record request authentication nonce")
            return jsonify(error="Request authentication unavailable."), 503
        g.request_user = user
        return view(*args, **kwargs)
    return wrapped
