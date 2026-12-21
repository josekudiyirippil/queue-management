"""Trace walk-in notifications without recording citizen or contact data."""

import json
import logging
import re
import socket
from time import monotonic
from uuid import uuid4

import requests
from flask import after_this_request, g, has_request_context

LOGGER = logging.getLogger("queue.notify.audit")
LOGGER.setLevel(logging.INFO)
LOGGER.propagate = False
if not LOGGER.handlers:
    LOGGER.addHandler(logging.StreamHandler())

POD = socket.gethostname()


def trace(event, **fields):
    """Log only for explicitly traced queue requests."""
    if has_request_context() and hasattr(g, "queue_notify"):
        if event == "queue_candidate" and "position" in fields:
            g.queue_notify["candidate_position"] = fields.pop("position")
        LOGGER.info(
            json.dumps(
                {"component": "queue-management-api", "pod": POD, "event": event, **g.queue_notify, **fields},
                separators=(",", ":"),
            )
        )


def begin_trace(flow):
    """One trace ID for an action, including all candidate citizens and channels."""
    if not has_request_context() or hasattr(g, "queue_notify"):
        return
    g.queue_notify = {"trace_id": uuid4().hex, "flow": flow}
    trace("queue_started")

    @after_this_request
    def finish(response):
        response.headers["X-Notification-Trace"] = g.queue_notify["trace_id"]
        trace("queue_finished", http_status=response.status_code)
        return response


def post_notification(channel, url, *, headers, json, timeout):
    """Preserve the caller's HTTP and exception handling, including non-queue calls."""
    if not has_request_context() or not hasattr(g, "queue_notify"):
        return requests.post(url, headers=headers, json=json, timeout=timeout)
    trace("dispatch_started", channel=channel)
    started = monotonic()
    try:
        response = requests.post(
            url,
            headers={**headers, "X-Notification-Trace": g.queue_notify["trace_id"]},
            json=json,
            timeout=timeout,
        )
    except Exception as exc:
        trace(
            "dispatch_error",
            channel=channel,
            error_type=type(exc).__name__,
            elapsed_ms=round((monotonic() - started) * 1000),
        )
        raise
    request_id = response.headers.get("X-Notification-Request-ID", "")
    trace(
        "dispatch_finished",
        channel=channel,
        http_status=response.status_code,
        request_id=request_id if re.fullmatch("[0-9a-f]{32}", request_id) else None,
        elapsed_ms=round((monotonic() - started) * 1000),
    )
    return response
