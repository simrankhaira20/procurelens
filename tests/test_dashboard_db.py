"""Tests for dashboard/db.py's connection-failure sanitization. A failed
Postgres connection must never surface psycopg's own exception text (which
includes host/user/port) to the dashboard UI -- only a generic, actionable
message. st.cache_resource does not cache a raised exception, so each call
below hits the real (monkeypatched) connect function."""

import psycopg
import pytest

from dashboard.db import get_connection


def test_connection_failure_is_sanitized(monkeypatch):
    def _raise_with_sensitive_detail(*args, **kwargs):
        raise psycopg.OperationalError(
            "connection failed: host=db.internal user=real_prod_user port=5432"
        )

    monkeypatch.setattr(psycopg, "connect", _raise_with_sensitive_detail)
    get_connection.clear()

    with pytest.raises(RuntimeError) as exc_info:
        get_connection()

    message = str(exc_info.value)
    assert "db.internal" not in message
    assert "real_prod_user" not in message
    assert "Could not connect to the database" in message


def test_connection_failure_raises_runtime_error_not_the_original(monkeypatch):
    def _raise(*args, **kwargs):
        raise psycopg.OperationalError("some internal detail")

    monkeypatch.setattr(psycopg, "connect", _raise)
    get_connection.clear()

    with pytest.raises(RuntimeError):
        get_connection()
