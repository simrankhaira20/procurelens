"""Page shell combining theme injection + sidebar nav + title block, so
every page starts with one call instead of repeating boilerplate."""

from .navigation import render_sidebar
from .theme import apply_theme
from .typography import page_subtitle, page_title


def page_shell(title: str, subtitle: str, active_nav: str) -> None:
    """Call once near the top of a page, right after st.set_page_config().
    active_nav must match a PAGES[i]['path'] entry in navigation.py."""
    apply_theme()
    render_sidebar(active_nav)
    page_title(title)
    if subtitle:
        page_subtitle(subtitle)
