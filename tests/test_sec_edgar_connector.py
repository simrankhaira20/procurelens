"""Unit tests for the SEC EDGAR connector. HTTP is mocked -- no network calls.
Covers the two-record-per-company fetch shape and the required User-Agent."""

from unittest.mock import Mock, patch

import pytest

from connectors.sec_edgar import SECEdgarConnector


def _submissions_with_10k(accession="0000320193-24-000123", primary_doc="aapl-10k.htm", filing_date="2024-11-01"):
    return {
        "filings": {
            "recent": {
                "form": ["8-K", "10-K", "10-Q"],
                "accessionNumber": ["0000320193-24-000100", accession, "0000320193-24-000200"],
                "primaryDocument": ["ex8k.htm", primary_doc, "ex10q.htm"],
                "filingDate": ["2024-10-01", filing_date, "2024-08-01"],
            }
        }
    }


def _submissions_without_10k():
    return {"filings": {"recent": {"form": ["8-K"], "accessionNumber": ["x"], "primaryDocument": ["x"], "filingDate": ["x"]}}}


@pytest.fixture
def connector():
    with patch("connectors.sec_edgar.settings") as mock_settings:
        mock_settings.sec_edgar_user_agent = "Test App test@example.com"
        return SECEdgarConnector()


def test_requires_user_agent_to_be_configured():
    with patch("connectors.sec_edgar.settings") as mock_settings:
        mock_settings.sec_edgar_user_agent = ""
        with pytest.raises(ValueError, match="SEC_EDGAR_USER_AGENT"):
            SECEdgarConnector()


def test_sets_user_agent_header(connector):
    assert connector.session.headers["User-Agent"] == "Test App test@example.com"


def test_fetch_yields_submissions_then_10k_document(connector):
    submissions_resp = Mock()
    submissions_resp.json.return_value = _submissions_with_10k()
    doc_resp = Mock()
    doc_resp.text = "<html>10-K body</html>"

    connector._request = Mock(side_effect=[submissions_resp, doc_resp])

    records = list(connector.fetch({"ciks": [320193]}))

    assert len(records) == 2
    assert records[0].source_record_id == "CIK320193_submissions"
    assert records[1].source_record_id == "0000320193-24-000123"
    assert records[1].payload["html"] == "<html>10-K body</html>"
    assert records[1].payload["cik"] == 320193


def test_fetch_skips_company_with_no_10k(connector):
    submissions_resp = Mock()
    submissions_resp.json.return_value = _submissions_without_10k()
    connector._request = Mock(return_value=submissions_resp)

    records = list(connector.fetch({"ciks": [999999]}))

    assert len(records) == 1  # submissions only, no document record
    assert records[0].source_record_id == "CIK999999_submissions"


def test_fetch_skips_company_whose_submissions_fetch_fails(connector):
    connector._request = Mock(side_effect=Exception("network error"))

    records = list(connector.fetch({"ciks": [1]}))

    assert records == []


def test_fetch_continues_to_next_company_after_one_fails(connector):
    submissions_resp = Mock()
    submissions_resp.json.return_value = _submissions_without_10k()

    connector._request = Mock(side_effect=[Exception("boom"), submissions_resp])

    records = list(connector.fetch({"ciks": [1, 2]}))

    assert len(records) == 1
    assert records[0].source_record_id == "CIK2_submissions"
