"""Check queue-to-notifications tracing with no network or database."""

import json
from unittest.mock import Mock, patch

import requests
from flask import Flask

from app.utilities.notification_email import send_email
from app.utilities.queue_notification_trace import LOGGER, begin_trace, post_notification


def test_trace_round_trip():
    app = Flask(__name__)
    app.config["NOTIFICATIONS_EMAIL_ENDPOINT"] = "https://example.invalid/email"
    events = []

    @app.post("/confirmation")
    def confirmation():
        begin_trace("confirmation")
        send_email("private-token", "subject", "private@example.com", "sender", "private-message")
        return {}

    response = Mock(headers={"X-Notification-Request-ID": "b" * 32}, status_code=200)
    with patch("requests.post", return_value=response) as post, patch.object(LOGGER, "info", side_effect=events.append):
        result = app.test_client().post("/confirmation")
    trace_id = result.headers["X-Notification-Trace"]
    assert post.call_args.kwargs["headers"]["X-Notification-Trace"] == trace_id
    assert all(json.loads(event)["trace_id"] == trace_id for event in events)
    assert json.loads(events[-2])["request_id"] == "b" * 32
    assert "private" not in str(events)


def test_trace_exposes_http_errors_and_timeouts():
    app = Flask(__name__)
    events = []
    options = {"headers": {}, "json": [], "timeout": 30}
    failure = Mock(headers={}, status_code=503)
    with app.test_request_context("/"), patch.object(LOGGER, "info", side_effect=events.append):
        begin_trace("automatic")
        with patch("requests.post", side_effect=[failure, requests.ReadTimeout("private")]):
            assert post_notification("sms", "https://example.invalid", **options) is failure
            try:
                post_notification("sms", "https://example.invalid", **options)
            except requests.ReadTimeout:
                pass
            else:
                raise AssertionError("Transport exception swallowed")
    assert json.loads(events[2])["http_status"] == 503
    assert json.loads(events[-1])["error_type"] == "ReadTimeout"
    assert "private" not in str(events)
