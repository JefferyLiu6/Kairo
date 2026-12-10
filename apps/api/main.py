"""Entry point for the Kairo demo server."""
import os

from dotenv import find_dotenv, load_dotenv

load_dotenv(find_dotenv(usecwd=False))

from kairo.core.observability.telemetry import configure_telemetry

configure_telemetry()

from kairo.api.app import app  # noqa: F401


# This module installs no signal handlers. uvicorn's own stop the server in order on SIGTERM and
# SIGINT: it closes the listening socket at once, so the proxy in front sees "connection refused"
# and holds new requests for the next process, then lets replies in flight finish. A handler here
# that raised SystemExit broke that: with connections open, the process stayed alive, still
# listening and answering nothing, until it was killed.

# How long a reply in flight gets to finish after a stop is asked for. Past it the turn is
# cancelled and recorded as interrupted. Under Docker's 10 seconds, after which it kills the process.
GRACEFUL_SHUTDOWN_SECONDS = 8


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("AGENT_PORT", "8766"))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False,
                timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS)
