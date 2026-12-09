"""Shared Postgres connection for every dashboard page. Cached with
st.cache_resource so Streamlit's rerun-on-every-interaction model doesn't
reconnect on every widget click -- one connection per browser session."""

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
