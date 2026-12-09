"""Shared Postgres connection for every dashboard page.

Cached with st.cache_resource, which is a PROCESS-WIDE singleton cache, not
a per-session one: every browser session connected to this Streamlit server
process gets back the exact same psycopg connection object. That's the
intended behavior here -- it avoids reconnecting on every widget click --
and it's fine for this project's actual deployment shape: a local, single-
user portfolio demo where one person uses one browser session at a time.

It is NOT safe as-is for a concurrent multi-user public deployment. A
single shared psycopg connection has no built-in protection against two
threads issuing queries at the same time (Streamlit serves each session on
its own thread), and `autocommit=True` doesn't change that -- concurrent
cursors on one connection can interleave in ways that corrupt results or
raise driver-level errors. Making this safe for real concurrent traffic
would mean switching to a connection pool (e.g. `psycopg_pool.ConnectionPool`)
or acquiring a fresh connection per operation instead of one long-lived
shared object -- neither of which is implemented here, since it isn't
needed for this project's actual usage pattern.
"""

import logging

import psycopg
import streamlit as st

from config.settings import settings

logger = logging.getLogger(__name__)


@st.cache_resource
def get_connection():
    try:
        return psycopg.connect(settings.database_url, autocommit=True)
    except Exception:
        # psycopg's own OperationalError message includes the host/port/
        # username it tried (confirmed: not the password) -- that's still
        # a connection detail this public-facing page shouldn't surface,
        # so the real exception is logged locally only, and a sanitized,
        # actionable message is what actually propagates to the UI.
        logger.exception("Failed to connect to the database")
        raise RuntimeError(
            "Could not connect to the database. Check that Postgres is running "
            "and DATABASE_URL in .env is configured correctly (see .env.example)."
        ) from None
