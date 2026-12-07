"""Unit tests for pipeline/text_extraction.py. No network, no DB -- fixture
HTML only, modeled on the real structure found in the stored SEC payloads
(inline XBRL with hidden display:none metadata blocks)."""

from pipeline.text_extraction import extract_text


def test_extracts_plain_paragraph_text():
    html = "<html><body><p>Hello world.</p><p>Second paragraph.</p></body></html>"
    text = extract_text(html)
    assert "Hello world." in text
    assert "Second paragraph." in text


def test_removes_script_and_style_tags():
    html = """
    <html><head><style>.a{color:red}</style></head>
    <body><script>alert('x')</script><p>Real content here.</p></body></html>
    """
    text = extract_text(html)
    assert "Real content here." in text
    assert "alert" not in text
    assert "color:red" not in text


def test_removes_nav_tags():
    html = "<html><body><nav>Home | About | Contact</nav><p>Actual body text.</p></body></html>"
    text = extract_text(html)
    assert "Actual body text." in text
    assert "Home | About" not in text


def test_removes_hidden_inline_xbrl_metadata():
    """Modeled directly on the real stored payload structure: visible text
    interleaved with <div style="display:none"> iXBRL metadata blocks."""
    html = """
    <html><body>
    <div style="display:none">
        <ix:header><ix:hidden>
            <ix:nonNumeric name="dei:EntityCentralIndexKey">0000016058</ix:nonNumeric>
        </ix:hidden></ix:header>
    </div>
    <p>CACI International Inc annual report narrative text.</p>
    </body></html>
    """
    text = extract_text(html)
    assert "CACI International Inc annual report narrative text." in text
    assert "EntityCentralIndexKey" not in text
    assert "0000016058" not in text


def test_removes_hidden_elements_with_spaced_style_value():
    html = '<html><body><div style="display: none">hidden text</div><p>visible text</p></body></html>'
    text = extract_text(html)
    assert "visible text" in text
    assert "hidden text" not in text


def test_preserves_heading_text():
    html = "<html><body><p>Item 1. Business</p><p>We design and build things.</p></body></html>"
    text = extract_text(html)
    assert "Item 1. Business" in text
    assert "We design and build things." in text


def test_table_cells_are_kept_as_separate_lines_not_run_together():
    html = "<table><tr><td>2024</td><td>1000000</td></tr><tr><td>2023</td><td>900000</td></tr></table>"
    text = extract_text(html)
    # Each cell becomes its own line -- numbers from adjacent cells must not
    # be concatenated into one unreadable token.
    assert "2024" in text.splitlines()
    assert "1000000" in text.splitlines()
    assert "20241000000" not in text


def test_empty_html_returns_empty_string():
    assert extract_text("") == ""
    assert extract_text("   ") == ""
    assert extract_text(None) == ""


def test_malformed_html_does_not_raise():
    malformed_variants = [
        "<html><body><p>Unclosed paragraph<div>Nested without closing",
        "<<<not even html>>>",
        "<html>" * 500,  # pathological but should not crash
        "plain text with no tags at all",
    ]
    for html in malformed_variants:
        text = extract_text(html)  # must not raise
        assert isinstance(text, str)


def test_malformed_html_still_extracts_whatever_text_it_can():
    html = "<html><body><p>Valid text before break<div>More text after unclosed tag"
    text = extract_text(html)
    assert "Valid text before break" in text
