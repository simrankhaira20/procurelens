"""Regression tests for dashboard/components/cards.py's escaped_identity_block --
canonical_name and uei are database-derived (ultimately from USAspending's own
supplier-name text, never sanitized at ingestion) and get interpolated into raw
HTML passed to st.markdown(..., unsafe_allow_html=True) on the Supplier
Intelligence page. A value containing markup must render as literal text,
never execute as HTML."""

from dashboard.components.cards import escaped_identity_block

TOKENS = {"text_primary": "#111111"}


def test_script_tag_in_canonical_name_is_escaped_not_executable():
    html_out = escaped_identity_block(TOKENS, "<script>alert(1)</script>", "UEI123")
    assert "<script>" not in html_out
    assert "</script>" not in html_out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out


def test_event_handler_payload_in_uei_is_escaped_not_executable():
    html_out = escaped_identity_block(TOKENS, "Acme Corp", "<img src=x onerror=alert(1)>")
    assert "<img" not in html_out
    assert "onerror=" not in html_out or "&lt;img" in html_out
    assert "&lt;img src=x onerror=alert(1)&gt;" in html_out


def test_both_fields_malicious_are_both_escaped():
    html_out = escaped_identity_block(
        TOKENS, "<svg/onload=alert(1)>", "'><script>alert(2)</script>"
    )
    assert "<svg" not in html_out
    assert "<script>" not in html_out
    assert "&lt;svg/onload=alert(1)&gt;" in html_out
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in html_out


def test_benign_values_render_unescaped_text_normally():
    html_out = escaped_identity_block(TOKENS, "Leidos, Inc.", "ABC123DEF456")
    assert "Leidos, Inc." in html_out
    assert "ABC123DEF456" in html_out


def test_ampersand_and_quotes_in_benign_name_are_still_escaped():
    # Confirms real-world punctuation (not just attack payloads) round-trips
    # correctly once escaped -- html.escape() turns & into &amp; etc., and
    # the raw apostrophe must not be mistaken for a quoted-attribute escape.
    html_out = escaped_identity_block(TOKENS, "Johnson & Johnson", "O'Brien's UEI")
    assert "Johnson &amp; Johnson" in html_out
    assert "O&#x27;Brien&#x27;s UEI" in html_out


def test_non_string_values_are_coerced_and_escaped_safely():
    html_out = escaped_identity_block(TOKENS, None, 12345)
    assert "None" in html_out
    assert "12345" in html_out
