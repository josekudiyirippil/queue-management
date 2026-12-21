"""Common Notify GC-compatible HTTP client."""

import logging
import re
from collections import Counter
from time import monotonic
from traceback import walk_tb
from uuid import uuid4

import requests
from flask import current_app

from .notify_trace import event


def _opaque_id(value):
    """Keep UUIDs and trace IDs only. Never log arbitrary response strings."""
    if isinstance(value, str) and re.fullmatch(
        r"[a-fA-F0-9]{32}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", value
    ):
        return value
    return None


class SubmissionError(RuntimeError):
    """Carry only non-sensitive diagnostics to the per-recipient handler."""

    def __init__(self, outcome, reason, **fields):
        super().__init__(reason)
        self.outcome = outcome
        self.fields = {"reason": reason, **fields}


def send_notification(channel, payload, *, attempt_id=None):
    """Submit once. A timeout or an ambiguous response is not a safe retry signal."""
    base_url = current_app.config.get("NOTIFY_API_BASE_URL", "").strip().rstrip("/")
    api_key = current_app.config.get("NOTIFY_API_KEY", "").strip()
    if not base_url or not api_key or not payload.get("template_id"):
        raise SubmissionError("failed", "missing_configuration")

    event("submit_started", channel=channel, attempt_id=attempt_id, template_id=_opaque_id(payload["template_id"]))
    try:
        response = requests.post(
            f"{base_url}/gcnotify/v2/notifications/{channel}",
            headers={"Authorization": f"ApiKey-v1 {api_key}", "Accept": "application/json"},
            json=payload,
            timeout=(5, 30),
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise SubmissionError("unknown", "transport", error_type=type(exc).__name__) from None

    status = response.status_code
    try:
        result = response.json()
    except ValueError:
        result = None
    upstream = result.get("upstream") if isinstance(result, dict) else None
    upstream_id = _opaque_id(upstream.get("request_id")) if isinstance(upstream, dict) else None
    details = {
        "provider_status": status,
        "gateway_id": _opaque_id(response.headers.get("X-Request-ID")),
        "upstream_id": upstream_id,
    }
    if status != 201:
        outcome = "rejected" if 400 <= status < 500 and status != 408 else "unknown"
        raise SubmissionError(outcome, "provider_http", **details)
    if not isinstance(result, dict) or not result.get("id"):
        raise SubmissionError("unknown", "invalid_acceptance", **details)
    return result


def send_batch(channel, items, build_payload, submit):
    """Continue after individual failures. Count one terminal event per item."""
    counts = Counter(accepted=0, rejected=0, failed=0, skipped=0, unknown=0)
    event("batch_started", channel=channel, total=len(items))
    for index, item in enumerate(items, 1):
        attempt_id = uuid4().hex
        started = monotonic()
        details = {}
        stage = "prepare"
        if channel == "sms" and isinstance(item, dict):
            kind = item.get("type", "REMINDER")
            details["message_type"] = kind if kind in ("REMINDER", "CHECKIN_CONFIRMATION", "CUSTOM") else "OTHER"
        try:
            payload = build_payload(item)
            if payload is None:
                outcome = "skipped"
                details["reason"] = "missing_phone"
            else:
                stage = "submit"
                result = submit(channel, payload, attempt_id=attempt_id)
                outcome = "accepted"
                details.update(provider_status=201, notification_id=_opaque_id(result.get("id")))
        except SubmissionError as exc:
            outcome = exc.outcome
            details.update(exc.fields)
        except Exception as exc:
            # Traceback text can contain a recipient, credentials or message content.
            outcome = "failed" if stage == "prepare" else "unknown"
            frames = [f"{frame.f_code.co_name}:{line}" for frame, line in walk_tb(exc.__traceback__)]
            details.update(reason=stage, error_type=type(exc).__name__, location=frames[-1] if frames else None)
        counts[outcome] += 1
        event(
            "recipient_result",
            channel=channel,
            attempt_id=attempt_id,
            recipient_index=index,
            outcome=outcome,
            elapsed_ms=round((monotonic() - started) * 1000),
            level={"accepted": logging.INFO, "skipped": logging.WARNING}.get(outcome, logging.ERROR),
            **details,
        )

    submitted = counts["accepted"] + counts["rejected"] + counts["unknown"]
    event("batch_finished", channel=channel, total=len(items), attempted=submitted, **counts)
