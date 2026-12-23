"""Protection for the public sign-in page.

Two limits, both checked before a password is verified:

* By email: after ``LOCK_AFTER`` wrong passwords within ``WINDOW``, that email cannot sign in for
  ``LOCK_MINUTES``, even with the right password. A correct sign-in clears the count. Unknown emails
  are counted the same way, so the lock does not reveal which emails exist.
* By address: one network address that keeps failing across many emails is paused too. This one is
  kept in memory, so it resets when the API restarts, which is fine for slowing down guessing.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque

from sqlalchemy import text
from sqlalchemy.orm import Session

LOCK_AFTER = int(os.environ.get("ENERSYNVRA_SIGNIN_LOCK_AFTER", "5"))
LOCK_MINUTES = int(os.environ.get("ENERSYNVRA_SIGNIN_LOCK_MINUTES", "15"))
WINDOW_MINUTES = 15
ADDRESS_LIMIT = int(os.environ.get("ENERSYNVRA_SIGNIN_ADDRESS_LIMIT", "30"))

_lock = threading.Lock()
_by_address: dict[str, deque[float]] = {}


def _key(email: str) -> str:
    return email.strip().lower()


def locked_minutes(s: Session, email: str) -> int | None:
    """Minutes left on a lock for this email, or None if it may try."""
    left = s.execute(text(
        "SELECT ceil(extract(epoch FROM locked_until - now()) / 60) FROM sign_in_failures "
        "WHERE email = :e AND locked_until > now()"), {"e": _key(email)}).scalar()
    return max(int(left), 1) if left is not None else None


def record_failure(s: Session, email: str) -> None:
    s.execute(text(
        "INSERT INTO sign_in_failures (email, failures, first_at) VALUES (:e, 1, now()) "
        "ON CONFLICT (email) DO UPDATE SET "
        "  failures = CASE WHEN sign_in_failures.first_at < now() - make_interval(mins => :w) "
        "                  THEN 1 ELSE sign_in_failures.failures + 1 END, "
        "  first_at = CASE WHEN sign_in_failures.first_at < now() - make_interval(mins => :w) "
        "                  THEN now() ELSE sign_in_failures.first_at END"),
        {"e": _key(email), "w": WINDOW_MINUTES})
    s.execute(text(
        "UPDATE sign_in_failures SET locked_until = now() + make_interval(mins => :m), failures = 0, first_at = now() "
        "WHERE email = :e AND failures >= :n"), {"e": _key(email), "m": LOCK_MINUTES, "n": LOCK_AFTER})


def clear(s: Session, email: str) -> None:
    s.execute(text("DELETE FROM sign_in_failures WHERE email = :e"), {"e": _key(email)})


def address_blocked(address: str) -> bool:
    now = time.monotonic()
    with _lock:
        q = _by_address.get(address)
        if not q:
            return False
        while q and q[0] < now - WINDOW_MINUTES * 60:
            q.popleft()
        return len(q) >= ADDRESS_LIMIT


def address_failed(address: str) -> None:
    with _lock:
        _by_address.setdefault(address, deque()).append(time.monotonic())
        if len(_by_address) > 10000:  # keep memory bounded under a flood of addresses
            _by_address.clear()
