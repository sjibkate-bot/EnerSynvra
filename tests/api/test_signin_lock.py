"""Sign-in protection for a public copy: wrong-password lock, address limit, production checks."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from enersynvra.platform import signin_guard
from enersynvra.platform.config import Settings, production_problems

from .conftest import ADMIN_URL, POSTGRES

pytestmark = pytest.mark.skipif(not POSTGRES, reason="PostgreSQL not reachable")

PASSWORD = "EnerVelo@2027"


def _clear(email: str) -> None:
    eng = create_engine(ADMIN_URL)
    with eng.begin() as c:
        c.execute(text("DELETE FROM sign_in_failures WHERE email = :e"), {"e": email})
    eng.dispose()


def _try(client, email: str, password: str, address: str = "203.0.113.10"):
    return client.post("/api/auth/login", json={"email": email, "password": password},
                       headers={"X-Forwarded-For": f"{address}, 172.18.0.5"})


def test_wrong_passwords_lock_the_email_then_clear(client):
    email = "kiran@iniksa.com"
    _clear(email)
    try:
        for _ in range(signin_guard.LOCK_AFTER - 1):
            assert _try(client, email, "wrong-guess").status_code == 401
        # One short of the limit, the right password still works and clears the count.
        assert _try(client, email, PASSWORD).status_code == 200
        for _ in range(signin_guard.LOCK_AFTER):
            assert _try(client, email, "wrong-guess").status_code == 401
        # Locked: even the right password is refused, with how long to wait. Case does not matter.
        r = _try(client, "Kiran@Iniksa.com", PASSWORD)
        assert r.status_code == 429 and "Try again in 15 minutes" in r.json()["detail"]
        # Other people are not affected.
        assert _try(client, "vikram@iniksa.com", PASSWORD).status_code == 200
    finally:
        _clear(email)
    assert _try(client, email, PASSWORD).status_code == 200


def test_unknown_emails_lock_the_same_way(client):
    email = "nobody-here@iniksa.com"
    _clear(email)
    try:
        for _ in range(signin_guard.LOCK_AFTER):
            r = _try(client, email, "guess", address="203.0.113.11")
            assert r.status_code == 401 and r.json()["detail"] == "Email or password is incorrect."
        assert _try(client, email, "guess", address="203.0.113.11").status_code == 429
    finally:
        _clear(email)


def test_one_address_failing_across_emails_is_paused(client, monkeypatch):
    monkeypatch.setattr(signin_guard, "ADDRESS_LIMIT", 3)
    address = "198.51.100.77"
    emails = [f"spray{i}@example.com" for i in range(4)]
    try:
        for e in emails[:3]:
            assert _try(client, e, "guess", address=address).status_code == 401
        r = _try(client, emails[3], "guess", address=address)
        assert r.status_code == 429 and "this connection" in r.json()["detail"]
        # Another address can still sign in.
        assert _try(client, "demo@iniksa.com", PASSWORD, address="198.51.100.78").status_code == 200
    finally:
        signin_guard._by_address.pop(address, None)
        for e in emails:
            _clear(e)


def test_health_says_whether_to_show_the_demo_password(client):
    assert client.get("/api/health").json()["demo_logins"] is True


def test_production_refuses_development_secrets():
    dev = Settings(env="production")
    problems = production_problems(dev)
    assert len(problems) == 3 and any("JWT" in p for p in problems)
    ok = Settings(env="production", jwt_secret="x" * 48,
                  database_url="postgresql+psycopg://enersynvra_app:Zq9s@db:5432/enersynvra",
                  admin_database_url="postgresql+psycopg://postgres:Kp3t@db:5432/enersynvra")
    assert production_problems(ok) == []
    assert production_problems(Settings()) == []  # a laptop copy is not checked
