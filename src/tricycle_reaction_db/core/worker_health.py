"""A local progress probe for single-process worker containers.

Only successful polls and real work advance the marker. A timer that keeps
running while a consumer is stuck must not make that consumer look healthy.
"""

import logging
import os
import tempfile
from pathlib import Path
from time import monotonic
from typing import Literal

logger = logging.getLogger(__name__)
_MARKER = "TRICYCLE_WORKER_HEARTBEAT_FILE"
_last_write: tuple[str, str, float] | None = None


def record_progress(state: Literal["idle", "busy"], *, poll_seconds: float = 0) -> None:
    """Publish at most once per 15 seconds or on a worker state transition."""
    global _last_write
    path = os.getenv(_MARKER)
    if not path:
        return
    now = monotonic()
    if _last_write and _last_write[:2] == (path, state) and now - _last_write[2] < 15:
        return
    _last_write = (path, state, now)
    # Allow slow imports and operator-configured poll intervals. A stale
    # status is diagnostic only. It never cancels a job or revokes a lease.
    max_age = max(300 if state == "busy" else 90, 2 * poll_seconds + 30)
    try:
        with tempfile.NamedTemporaryFile(dir=Path(path).parent, mode="w", delete=False) as marker:
            marker.write(f"{state} {now} {max_age}\n")
        os.replace(marker.name, path)
    except OSError:
        logger.exception("could not publish worker progress")


def check_progress() -> bool:
    """Probe the worker without importing the application or opening a DB connection."""
    try:
        state, written, max_age = Path(os.environ[_MARKER]).read_text().split()
        age = monotonic() - float(written)
        print(f"state={state} last_progress_seconds={age:.1f}")
        return state in ("idle", "busy") and 0 <= age <= float(max_age)
    except (KeyError, OSError, ValueError):
        print("worker progress unavailable")
        return False


if __name__ == "__main__":
    raise SystemExit(0 if check_progress() else 1)
