"""Structured notification events. Never pass payloads, raw errors or headers."""

import json
import logging
import re
import socket
from time import monotonic
from uuid import uuid4

from flask import g, has_request_context, request

LOGGER = logging.getLogger("notify.audit")
LOGGER.setLevel(logging.INFO)
LOGGER.propagate = False
if not LOGGER.handlers:
    LOGGER.addHandler(logging.StreamHandler())

POD = socket.gethostname()
CHANNELS = {f"/api/v1/notifications/{c}": c for c in ("email", "sms")}


def event(name, *, level=logging.INFO, **fields):
    """Use only internal labels, counts and opaque IDs."""
    context = getattr(g, "notify_context", {}) if has_request_context() else {}
    LOGGER.log(
        level,
        json.dumps(
            {
                "component": "notifications-api",
                "pod": POD,
                "event": name,
                "level": logging.getLevelName(level),
                **context,
                **fields,
            },
            separators=(",", ":"),
        ),
    )


def install_trace(app):
    """Trace even requests that fail authentication or JSON parsing."""

    @app.before_request
    def start_trace():
        channel = CHANNELS.get(request.path.rstrip("/"))
        if channel and request.method == "POST":
            supplied = request.headers.get("X-Notification-Trace", "")
            request_id = uuid4().hex
            g.notify_started = monotonic()
            g.notify_context = {
                "channel": channel,
                "request_id": request_id,
                "trace_id": supplied if re.fullmatch("[0-9a-f]{32}", supplied) else request_id,
            }
            event("request_received")

    @app.after_request
    def finish_trace(response):
        if hasattr(g, "notify_context"):
            response.headers["X-Notification-Request-ID"] = g.notify_context["request_id"]
            event(
                "request_finished",
                http_status=response.status_code,
                elapsed_ms=round((monotonic() - g.notify_started) * 1000),
            )
        return response
