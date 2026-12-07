"""Extracts clean, readable text from a SEC EDGAR 10-K's HTML. No PDF/OCR --
EDGAR filings are HTML-native for this MVP.

Modern SEC filings are Inline XBRL (confirmed by inspecting the real stored
payloads in raw_records.payload.html): visible narrative text is interleaved
with hidden <ix:...> metadata tags, almost always wrapped in an element whose
inline style includes `display:none`. Left in, those produce duplicated,
garbled tag soup in the extracted text -- they are stripped explicitly below,
not just left to BeautifulSoup's default get_text().

Deliberately simple: this only needs text good enough to chunk and embed,
not a faithful visual reconstruction. Table cells are kept as separate lines
(via get_text(separator="\\n")) so numbers in adjacent cells don't run
together, which is enough tabular fidelity for retrieval at this scale.
"""

import logging
import re

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

_HIDDEN_STYLE_PATTERN = re.compile(r"display\s*:\s*none", re.IGNORECASE)


def extract_text(html: str) -> str:
    """Returns clean, line-broken text. Returns "" for empty/malformed input
    rather than raising -- a document with nothing extractable is a normal,
    handle-able outcome for the caller, not a crash."""
    if not html or not html.strip():
        return ""

    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        logger.warning("failed to parse HTML, returning empty text", exc_info=True)
        return ""

    for tag in soup.find_all(["script", "style", "nav", "head"]):
        tag.decompose()

    # Hidden iXBRL metadata -- duplicated facts, not real narrative content.
    for tag in soup.find_all(style=_HIDDEN_STYLE_PATTERN):
        tag.decompose()

    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    return "\n".join(lines)
