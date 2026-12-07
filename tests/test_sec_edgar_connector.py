"""Unit tests for the SEC EDGAR connector. HTTP is mocked -- no network calls.
Covers the two-record-per-company fetch shape, the required User-Agent, and
-- the focus of this file -- that failures are reported as FetchFailure
rather than silently skipped, while a company with no 10-K on file is NOT
treated as a failure.
"""

from unittest.mock import Mock, patch

import pytest

from connectors.base import FetchFailure, RawRecord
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
    assert all(isinstance(r, RawRecord) for r in records)
    assert records[0].source_record_id == "CIK320193_submissions"
    assert records[1].source_record_id == "0000320193-24-000123"
    assert records[1].payload["html"] == "<html>10-K body</html>"
    assert records[1].payload["cik"] == 320193


def test_company_with_no_10k_is_not_a_failure(connector):
    """Expected absence of a 10-K must not be reported as a FetchFailure."""
    submissions_resp = Mock()
    submissions_resp.json.return_value = _submissions_without_10k()
    connector._request = Mock(return_value=submissions_resp)

    items = list(connector.fetch({"ciks": [999999]}))

    assert len(items) == 1
    assert isinstance(items[0], RawRecord)
    assert items[0].source_record_id == "CIK999999_submissions"
    assert not any(isinstance(i, FetchFailure) for i in items)


def test_failed_submissions_fetch_yields_fetch_failure_with_cik(connector):
    connector._request = Mock(side_effect=Exception("network error"))

    items = list(connector.fetch({"ciks": [42]}))

    assert len(items) == 1
    assert isinstance(items[0], FetchFailure)
    assert items[0].source_record_id == "CIK42_submissions"
    assert "42" in items[0].error


def test_failed_10k_document_download_yields_fetch_failure_with_accession(connector):
    submissions_resp = Mock()
    submissions_resp.json.return_value = _submissions_with_10k(accession="0000320193-24-000999")
    connector._request = Mock(side_effect=[submissions_resp, Exception("timed out")])

    items = list(connector.fetch({"ciks": [320193]}))

    assert len(items) == 2
    assert isinstance(items[0], RawRecord)  # submissions still succeeded
    assert isinstance(items[1], FetchFailure)
    assert items[1].source_record_id == "0000320193-24-000999"
    assert "320193" in items[1].error
    assert "0000320193-24-000999" in items[1].error


def test_fetch_continues_to_next_company_after_a_failure(connector):
    submissions_resp = Mock()
    submissions_resp.json.return_value = _submissions_without_10k()
    connector._request = Mock(side_effect=[Exception("boom"), submissions_resp])

    items = list(connector.fetch({"ciks": [1, 2]}))

    assert len(items) == 2
    assert isinstance(items[0], FetchFailure)
    assert items[0].source_record_id == "CIK1_submissions"
    assert isinstance(items[1], RawRecord)
    assert items[1].source_record_id == "CIK2_submissions"


def test_mixed_success_and_failure_across_three_companies(connector):
    """One company fails outright, one has no 10-K, one fully succeeds --
    exercises the three distinct outcomes in a single run."""
    ok_submissions = Mock()
    ok_submissions.json.return_value = _submissions_with_10k(accession="ACC-1")
    doc_resp = Mock()
    doc_resp.text = "<html>ok</html>"
    no_10k_submissions = Mock()
    no_10k_submissions.json.return_value = _submissions_without_10k()

    connector._request = Mock(
        side_effect=[
            Exception("CIK 1 network failure"),  # company 1: submissions fail
            no_10k_submissions,                   # company 2: submissions ok, no 10-K
            ok_submissions,                        # company 3: submissions ok
            doc_resp,                               # company 3: 10-K document ok
        ]
    )

    items = list(connector.fetch({"ciks": [1, 2, 3]}))

    failures = [i for i in items if isinstance(i, FetchFailure)]
    records = [i for i in items if isinstance(i, RawRecord)]
    assert len(failures) == 1
    assert failures[0].source_record_id == "CIK1_submissions"
    assert len(records) == 3  # company 2 submissions, company 3 submissions + 10-K
