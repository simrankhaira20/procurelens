"""Shared Postgres connection for every dashboard page. Cached with
st.cache_resource so Streamlit's rerun-on-every-interaction model doesn't
reconnect on every widget click -- one connection per browser session."""

import psycopg
import streamlit as st

from config.settings import settings


@st.cache_resource
def get_connection():
    return psycopg.connect(settings.database_url, autocommit=True)
