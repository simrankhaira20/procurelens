"""Tests for dashboard/components/theme.py token selection and theme
state switching. Uses a plain dict to stand in for st.session_state,
since Streamlit's real session_state requires a running app context."""

import streamlit as st

from dashboard.components.theme import (
    DARK_TOKENS,
    LIGHT_TOKENS,
    THEME_SESSION_KEY,
    get_theme_name,
    get_tokens,
    toggle_theme,
)


def setup_function():
    # st.session_state behaves like a dict outside a real app run.
    if THEME_SESSION_KEY in st.session_state:
        del st.session_state[THEME_SESSION_KEY]


def test_defaults_to_dark_theme_when_unset():
    assert get_theme_name() == "dark"
    assert get_tokens() == DARK_TOKENS


def test_toggle_switches_light_to_dark():
    st.session_state[THEME_SESSION_KEY] = "light"
    toggle_theme()
    assert get_theme_name() == "dark"
    assert get_tokens() == DARK_TOKENS


def test_toggle_switches_dark_to_light():
    st.session_state[THEME_SESSION_KEY] = "dark"
    toggle_theme()
    assert get_theme_name() == "light"
    assert get_tokens() == LIGHT_TOKENS


def test_light_and_dark_tokens_define_the_same_keys():
    assert set(LIGHT_TOKENS.keys()) == set(DARK_TOKENS.keys())


def test_light_and_dark_tokens_have_distinct_values():
    assert LIGHT_TOKENS != DARK_TOKENS
