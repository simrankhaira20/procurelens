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
    # "City at night" palette, matched to the Pulse/NYC portfolio piece so
    # both projects read as one visual identity in a demo reel -- gold as
    # the single primary accent (was blue), teal as the secondary/positive
    # accent, a warmer off-white instead of a cool one.
    "bg_primary": "#0B0E14",
    "bg_secondary": "#141A24",
    "bg_tertiary": "#1B2330",
    "border": "#2A3242",
    "text_primary": "#F4F1EC",
    "text_secondary": "#8B93A3",
    "text_tertiary": "#5F6B80",
    "accent": "#F5B700",
    "accent_hover": "#FFD23F",
    "success": "#3DD6C4",
    "warning": "#CC8B3C",
    "danger": "#E2654B",
    "chart_grid": "#2A3242",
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
@import url('https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,600;9..144,700&family=Inter:wght@400;500;600;700&display=swap');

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
    font-family: 'Inter', -apple-system, sans-serif;
}}

h1, h2, h3 {{
    font-family: 'Fraunces', Georgia, serif;
    font-weight: 600;
}}

[data-testid="stMetricValue"] {{
    font-family: 'Fraunces', Georgia, serif;
    font-variant-numeric: tabular-nums;
    color: var(--pl-accent);
}}

[data-testid="stHeader"] {{
    background-color: transparent;
}}

/* Streamlit's own default (96px top / 160px bottom) is sized to clear a
   taller legacy toolbar and leaves a dead band above every page's title
   and a long empty run below its last element -- 60px clears the real
   56px-tall header with a touch of breathing room, no more. */
[data-testid="stMainBlockContainer"] {{
    padding-top: 60px;
    padding-bottom: 2.5rem;
    max-width: 1280px;
}}

[data-testid="stVerticalBlock"] {{
    gap: 0.9rem;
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

/* Streamlit's own metric label/value divs hardcode nowrap + ellipsis, which
   silently truncates (even mid-digit, e.g. "$234.8B" -> "$23...") once a KPI
   row has more than 2-3 narrow columns -- letting the label wrap, and
   shrinking the value's font size below ~900px, keeps every figure fully
   readable instead of clipped. */
[data-testid="stMetricLabel"] > div {{
    white-space: normal;
    overflow: visible;
    text-overflow: clip;
}}

[data-testid="stMetricValue"] > div {{
    white-space: nowrap;
    overflow: visible;
    text-overflow: clip;
}}

@media (max-width: 900px) {{
    [data-testid="stMetricValue"] {{
        font-size: 1.4rem;
    }}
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

/* st.info/success/warning/error (empty_state/error_state and friends) ship
   with Streamlit's own baked-in blue/green/amber/red, independent of this
   theme's tokens -- without this, every empty-state banner clashes against
   the gold/teal palette used everywhere else. */
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) {{
    background-color: color-mix(in srgb, var(--pl-accent) 16%, transparent);
    color: var(--pl-accent);
}}

[data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) {{
    background-color: color-mix(in srgb, var(--pl-success) 16%, transparent);
    color: var(--pl-success);
}}

[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) {{
    background-color: color-mix(in srgb, var(--pl-warning) 16%, transparent);
    color: var(--pl-warning);
}}

[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) {{
    background-color: color-mix(in srgb, var(--pl-danger) 16%, transparent);
    color: var(--pl-danger);
}}

div[data-testid="stButton"] button,
div[data-testid="stFormSubmitButton"] button {{
    background-color: var(--pl-bg-secondary);
    color: var(--pl-text-primary);
    border: 1px solid var(--pl-border);
    transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}}

div[data-testid="stButton"] button:hover,
div[data-testid="stFormSubmitButton"] button:hover {{
    background-color: var(--pl-bg-tertiary);
    color: var(--pl-accent);
    border-color: var(--pl-accent);
}}

a {{
    transition: opacity 0.15s ease;
}}

a:hover {{
    opacity: 0.8;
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
