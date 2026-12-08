"""
Error tracking with Sentry. Off unless SENTRY_DSN is set.

What is sent is an error's type, message and stack trace (with the lines of source
around each frame), the pattern of the route it happened on, the server's name, and
any log record of level ERROR. What is not sent is switched off here, because this
version of the SDK collects most of it unless told otherwise: request bodies (the
user's message), cookies, headers, query strings, the address itself, the account's
email and network address, the values of local variables (which hold message and
calendar text), the text going to and from the model, and the trail of log lines
and outgoing requests before the error. The integrations that instrument the model
clients are not loaded at all.

An exception's message and an ERROR log line are sent as written. So an error that
quotes its input carries that text, and a line such as "error for user <id>" carries
the account's internal id. The agent step log, which holds what the user said, is
never sent.

Env vars:
  SENTRY_DSN          the project's DSN; unset means nothing is sent
  SENTRY_ENVIRONMENT  the name errors are filed under (default "production")
"""
from __future__ import annotations

import logging
import os
from typing import Any, Mapping, Optional

# Loggers whose records carry what the user said; an error logged there is not sent.
_NOT_REPORTED = ("kairo.agent", "kairo.telemetry")

_COLLECT_NOTHING_PERSONAL: dict[str, Any] = {
    "user_info": False,
    "cookies": {"mode": "off"},
    "http_headers": {"request": {"mode": "off"}},
    "http_bodies": [],
    "url_query_params": {"mode": "off"},
    "gen_ai": {"inputs": False, "outputs": False},
    "mcp": {"inputs": False, "outputs": False},
    "graphql": {"document": False, "variables": False},
    "database_query_data": False,
    "stack_frame_variables": False,
}


def without_the_address(event: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any]:
    """Drop the address an error happened at: its path can hold a session's name. The route's
    pattern stays, as the event's transaction."""
    request = event.get("request")
    if isinstance(request, dict):
        event["request"] = {"method": request["method"]} if "method" in request else {}
    return event


def error_tracking_options(env: Mapping[str, str]) -> Optional[dict[str, Any]]:
    """The options Sentry is started with, or None when no DSN is set."""
    dsn = env.get("SENTRY_DSN", "").strip()
    if not dsn:
        return None
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration
    from sentry_sdk.integrations.starlette import StarletteIntegration

    return {
        "dsn": dsn,
        "environment": env.get("SENTRY_ENVIRONMENT", "").strip() or "production",
        "data_collection": dict(_COLLECT_NOTHING_PERSONAL),
        "max_breadcrumbs": 0,
        "auto_session_tracking": False,
        "before_send": without_the_address,
        # Only the web framework and error-level logs. Left to itself the SDK also hooks the model
        # clients and LangChain, which is where the prompts are.
        "auto_enabling_integrations": False,
        "integrations": [StarletteIntegration(), FastApiIntegration(),
                         LoggingIntegration(level=None, event_level=logging.ERROR, breadcrumb_level=None)],
    }


def configure_error_tracking() -> bool:
    """Start Sentry if SENTRY_DSN is set. Returns whether it was started."""
    options = error_tracking_options(os.environ)
    if options is None:
        return False
    import sentry_sdk
    from sentry_sdk.integrations.logging import ignore_logger_for_events

    sentry_sdk.init(**options)
    for name in _NOT_REPORTED:
        ignore_logger_for_events(name)
    return True
