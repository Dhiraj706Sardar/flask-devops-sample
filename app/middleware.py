import functools
import json
import re
import time
import uuid
from typing import Any

from flask import Flask, current_app, g, jsonify, request
from werkzeug.exceptions import HTTPException

from app.cache import get_cache

_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

_STATUS_CODES: dict[int, str] = {
    400: "validation_error",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "unprocessable_entity",
    429: "rate_limited",
    500: "internal_error",
}


def get_request_id() -> str:
    """Return the active request correlation ID, generating one if absent."""
    req_id = getattr(g, "request_id", None)
    if not req_id:
        req_id = str(uuid.uuid4())
        g.request_id = req_id
    return req_id


def json_error(
    status: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
):
    """Build a standardized JSON error response envelope."""
    error_body: dict[str, Any] = {
        "code": code,
        "message": message,
        "request_id": get_request_id(),
    }
    if details is not None:
        error_body["details"] = details

    response = jsonify({"error": error_body})
    response.status_code = status
    if headers:
        for key, value in headers.items():
            response.headers[key] = value
    return response


def _handle_http_exception(exc: HTTPException):
    status = exc.code or 500
    code = _STATUS_CODES.get(status, "http_error" if status < 500 else "internal_error")
    message = exc.description or exc.name or "Request error"
    return json_error(status, code, message)


def _handle_unexpected_exception(exc: Exception):
    if isinstance(exc, HTTPException):
        return _handle_http_exception(exc)
    req_id = get_request_id()
    current_app.logger.exception("Unhandled exception [request_id=%s]", req_id, exc_info=exc)
    return json_error(500, "internal_error", "Internal server error")


def rate_limit(limit_config_key: str, scope: str):
    """Fixed-window rate limiting decorator backed by CacheClient.incr."""

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            limit = int(current_app.config.get(limit_config_key, 120))
            if limit <= 0:
                return fn(*args, **kwargs)

            forwarded_for = request.headers.get("X-Forwarded-For", "")
            client_ip = forwarded_for.split(",")[0].strip() or request.remote_addr or "unknown"

            if scope == "auth":
                identifier = f"{client_ip}:{request.endpoint or request.path}"
            else:
                current_user = getattr(g, "current_user", None)
                if isinstance(current_user, dict) and current_user.get("id") is not None:
                    identifier = f"u:{current_user['id']}"
                else:
                    identifier = f"ip:{client_ip}"

            now = time.time()
            bucket = f"rl:{scope}:{identifier}:{int(now // 60)}"
            count = get_cache().incr(bucket, ttl_seconds=60)
            remaining = max(limit - count, 0)
            g._rate_limit_headers = {
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": str(remaining),
            }

            if count > limit:
                retry_after = max(60 - int(now % 60), 1)
                return json_error(
                    429,
                    "rate_limited",
                    "Rate limit exceeded",
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Limit": str(limit),
                        "X-RateLimit-Remaining": "0",
                    },
                )

            return fn(*args, **kwargs)

        return wrapper

    return decorator


def register_middleware(app: Flask) -> None:
    """Register request correlation, structured logging, and JSON error handlers."""

    @app.before_request
    def _attach_request_context() -> None:
        g.request_start_time = time.monotonic()
        raw_id = request.headers.get("X-Request-ID", "").strip()
        if _REQUEST_ID_RE.fullmatch(raw_id):
            g.request_id = raw_id
        else:
            g.request_id = str(uuid.uuid4())

    @app.after_request
    def _finalize_request(response):
        req_id = get_request_id()
        response.headers["X-Request-ID"] = req_id

        rate_headers = getattr(g, "_rate_limit_headers", None)
        if rate_headers:
            for key, value in rate_headers.items():
                if key not in response.headers:
                    response.headers[key] = value

        start_time = getattr(g, "request_start_time", None)
        duration_ms = (
            round((time.monotonic() - start_time) * 1000, 2)
            if start_time is not None
            else 0.0
        )

        current_user = getattr(g, "current_user", None)
        user_id = current_user.get("id") if isinstance(current_user, dict) else None
        workspace_id = getattr(g, "workspace_id", None)

        log_payload = {
            "request_id": req_id,
            "method": request.method,
            "path": request.path,
            "status": response.status_code,
            "duration_ms": duration_ms,
            "user_id": user_id,
            "workspace_id": workspace_id,
        }
        current_app.logger.info(json.dumps(log_payload, separators=(",", ":")))
        return response

    app.register_error_handler(HTTPException, _handle_http_exception)
    for status_code in _STATUS_CODES:
        app.register_error_handler(status_code, _handle_http_exception)
    app.register_error_handler(Exception, _handle_unexpected_exception)
