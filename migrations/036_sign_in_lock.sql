-- Wrong-password lock: after repeated wrong passwords for one email, sign-in pauses for a while.
-- Kept by email (lower case) before anyone is signed in, so it sits outside the tenant tables
-- and holds no tenant data; an unknown email is counted the same way, so the lock reveals nothing.
CREATE TABLE IF NOT EXISTS sign_in_failures (
    email        text PRIMARY KEY,
    failures     integer NOT NULL DEFAULT 0,
    first_at     timestamptz NOT NULL DEFAULT now(),
    locked_until timestamptz
);

GRANT SELECT, INSERT, UPDATE, DELETE ON sign_in_failures TO enersynvra_app;
