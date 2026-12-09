"""Theme tokens and CSS injection for the ProcureLens dashboard.

Theme state lives in st.session_state (not browser storage, per the
redesign brief) so it works identically across Streamlit's rerun model.
Tokens target Streamlit's own data-testid attributes rather than
replacing Streamlit's rendering -- we are restyling existing DOM, not
swapping frameworks.
"""

import streamlit as st

LIGHT_TOKENS = {
    "bg_primary": "#FFFFFF",
    "bg_secondary": "#F7F8FA",
    "bg_tertiary": "#EEF1F5",
    "border": "#E2E5EA",
    "text_primary": "#14181F",
    "text_secondary": "#515866",
    "text_tertiary": "#8A909C",
    "accent": "#1F5EFF",
    "accent_hover": "#1448D6",
    "success": "#1A8A5B",
    "warning": "#B7791E",
    "danger": "#C8372F",
    "chart_grid": "#E2E5EA",
}

DARK_TOKENS = {
    "bg_primary": "#13161C",
    "bg_secondary": "#1A1E26",
    "bg_tertiary": "#232833",
    "border": "#2E3440",
    "text_primary": "#F2F4F7",
    "text_secondary": "#B0B6C2",
    "text_tertiary": "#7A8190",
    "accent": "#5B8DFF",
    "accent_hover": "#7FA3FF",
    "success": "#3FC088",
    "warning": "#E0AC4F",
    "danger": "#E2635C",
    "chart_grid": "#2E3440",
}

THEME_SESSION_KEY = "pl_theme"


def get_theme_name() -> str:
    return st.session_state.get(THEME_SESSION_KEY, "dark")


def get_tokens() -> dict:
    return DARK_TOKENS if get_theme_name() == "dark" else LIGHT_TOKENS


def toggle_theme() -> None:
    st.session_state[THEME_SESSION_KEY] = (
        "light" if get_theme_name() == "dark" else "dark"
    )


def _build_css(tokens: dict) -> str:
    return f"""
<style>
:root {{
    --pl-bg-primary: {tokens['bg_primary']};
    --pl-bg-secondary: {tokens['bg_secondary']};
    --pl-bg-tertiary: {tokens['bg_tertiary']};
    --pl-border: {tokens['border']};
    --pl-text-primary: {tokens['text_primary']};
    --pl-text-secondary: {tokens['text_secondary']};
    --pl-text-tertiary: {tokens['text_tertiary']};
    --pl-accent: {tokens['accent']};
    --pl-accent-hover: {tokens['accent_hover']};
    --pl-success: {tokens['success']};
    --pl-warning: {tokens['warning']};
    --pl-danger: {tokens['danger']};
    --pl-chart-grid: {tokens['chart_grid']};
}}

html, body, [data-testid="stAppViewContainer"] {{
    background-color: var(--pl-bg-primary);
    color: var(--pl-text-primary);
}}

[data-testid="stHeader"] {{
    background-color: transparent;
}}

[data-testid="stSidebar"] {{
    background-color: var(--pl-bg-secondary);
    border-right: 1px solid var(--pl-border);
}}

[data-testid="stSidebarNav"] {{
    display: none;
}}

[data-testid="stSidebar"] [data-testid="stPageLink"] p,
[data-testid="stSidebar"] [data-testid="stPageLink"] span,
[data-testid="stSidebar"] [data-testid="stPageLink"] svg {{
    color: var(--pl-text-primary) !important;
    fill: var(--pl-text-primary) !important;
}}

[data-testid="stSidebar"] [data-testid="stPageLink"][aria-disabled="true"] p,
[data-testid="stSidebar"] [data-testid="stPageLink"][aria-disabled="true"] span,
[data-testid="stSidebar"] [data-testid="stPageLink"][aria-disabled="true"] svg {{
    color: var(--pl-accent) !important;
    fill: var(--pl-accent) !important;
}}

[data-testid="stMetric"] {{
    background-color: var(--pl-bg-secondary);
    border: 1px solid var(--pl-border);
    border-radius: 10px;
    padding: 14px 16px;
}}

[data-testid="stMetricLabel"] {{
    color: var(--pl-text-secondary);
}}

[data-testid="stMetricValue"] {{
    color: var(--pl-text-primary);
}}

[data-testid="stVerticalBlockBorderWrapper"] {{
    border-color: var(--pl-border) !important;
}}

[data-testid="stChatMessage"] {{
    background-color: var(--pl-bg-secondary);
    border: 1px solid var(--pl-border);
    border-radius: 10px;
}}

[data-testid="stChatMessage"] p,
[data-testid="stChatMessage"] li,
[data-testid="stChatMessage"] span,
[data-testid="stChatMessage"] div {{
    color: var(--pl-text-primary);
}}

[data-testid="stChatInput"] textarea {{
    color: var(--pl-text-primary);
}}

div[data-testid="stButton"] button,
div[data-testid="stFormSubmitButton"] button {{
    background-color: var(--pl-bg-secondary);
    color: var(--pl-text-primary);
    border: 1px solid var(--pl-border);
}}

div[data-testid="stButton"] button:hover,
div[data-testid="stFormSubmitButton"] button:hover {{
    background-color: var(--pl-bg-tertiary);
    color: var(--pl-accent);
    border-color: var(--pl-accent);
}}

hr {{
    border-color: var(--pl-border);
}}

a, a:visited {{
    color: var(--pl-accent);
}}

[data-testid="stDataFrame"] {{
    border: 1px solid var(--pl-border);
    border-radius: 8px;
}}

.pl-badge {{
    display: inline-block;
    padding: 2px 10px;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 600;
    letter-spacing: 0.01em;
}}

.pl-card {{
    background-color: var(--pl-bg-secondary);
    border: 1px solid var(--pl-border);
    border-radius: 10px;
    padding: 16px 18px;
}}

.pl-caption {{
    color: var(--pl-text-tertiary);
    font-size: 0.82rem;
}}
</style>
"""


def apply_theme() -> None:
    """Inject the current theme's CSS variables. Call once near the top
    of every page, after st.set_page_config()."""
    st.markdown(_build_css(get_tokens()), unsafe_allow_html=True)
