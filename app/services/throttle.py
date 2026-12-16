"""Small in-process rate limiter for actions that cost Riot API calls (registration, icon checks).

Each gunicorn worker keeps its own counters, so the real limit is `limit` times the number of workers.
That is enough to stop someone from hammering the Riot key through the sign-up form.
"""
import threading
import time
from collections import defaultdict, deque

_lock = threading.Lock()
_hits = defaultdict(deque)


def allow(key, limit, window_seconds):
    """Record one hit for `key` and return False if it went over `limit` hits in the window."""
    now = time.monotonic()
    with _lock:
        hits = _hits[key]
        while hits and now - hits[0] > window_seconds:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        return True


def reset():
    with _lock:
        _hits.clear()
