"""SEC EDGAR connector. No API key, but SEC requires a descriptive User-Agent
(returns HTTP 403 without one) and enforces a 10 req/sec fair-access limit.

Two records per company: the filing history (submissions JSON) and the most
recent 10-K's actual document text. Both are preserved verbatim in
raw_records -- this connector only fetches and stores; chunking/embedding is
Day 4's job.

Failure reporting: a failed submissions fetch or a failed 10-K download each
yield a FetchFailure (counted and recorded by ingest_runner) rather than being
silently swallowed. A company simply having no 10-K on file is NOT a failure
-- it's an expected, legitimate outcome and is not reported as one.
"""

import logging
from typing import Iterator, Optional, Union

from config.settings import settings
from connectors.base import BaseConnector, FetchFailure, RawRecord

logger = logging.getLogger(__name__)

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVES_BASE = "https://www.sec.gov/Archives/edgar/data"


class SECEdgarConnector(BaseConnector):
    source_name = "sec_edgar"
    # 10 req/sec fair-access limit -- 0.12s keeps real margin under it.
    min_request_interval_seconds = 0.12

    def __init__(self):
        super().__init__()
        if not settings.sec_edgar_user_agent:
            raise ValueError(
                "SEC_EDGAR_USER_AGENT must be set in .env -- SEC returns HTTP 403 "
                "without a descriptive User-Agent (app name + contact email)."
            )
        self.session.headers.update({"User-Agent": settings.sec_edgar_user_agent})

    def fetch(self, run_config: dict) -> Iterator[Union[RawRecord, FetchFailure]]:
        """run_config: {"ciks": [1336920, 1443646, ...]}"""
        for cik in run_config["ciks"]:
            try:
                submissions = self._fetch_submissions_raw(cik)
            except Exception as exc:
                logger.warning("failed to fetch submissions for CIK=%s", cik, exc_info=True)
                yield FetchFailure(source_record_id=f"CIK{cik}_submissions", error=f"CIK={cik}: {exc}")
                continue  # can't look for a 10-K without the filing history

            yield RawRecord(source_record_id=f"CIK{cik}_submissions", payload=submissions)

            filing = self._most_recent_10k(submissions)
            if filing is None:
                # Expected absence, not a failure -- e.g. a company that only
                # files 10-Ks occasionally, or whose history doesn't include one.
                logger.info("no 10-K found in filing history for CIK=%s", cik)
                continue

            try:
                document = self._fetch_filing_document_raw(cik, filing)
            except Exception as exc:
                logger.warning(
                    "failed to fetch 10-K document for CIK=%s accession=%s",
                    cik, filing["accession_number"], exc_info=True,
                )
                yield FetchFailure(
                    source_record_id=filing["accession_number"],
                    error=f"CIK={cik} accession={filing['accession_number']}: {exc}",
                )
                continue

            yield RawRecord(source_record_id=filing["accession_number"], payload=document)

    def _fetch_submissions_raw(self, cik: int) -> dict:
        """Raises on any failure (network, HTTP, malformed JSON) -- fetch()
        is responsible for turning that into a FetchFailure."""
        response = self._request("GET", SUBMISSIONS_URL.format(cik=cik))
        return response.json()

    @staticmethod
    def _most_recent_10k(submissions: dict) -> Optional[dict]:
        recent = (submissions.get("filings") or {}).get("recent") or {}
        forms = recent.get("form", [])
        accession_numbers = recent.get("accessionNumber", [])
        primary_documents = recent.get("primaryDocument", [])
        filing_dates = recent.get("filingDate", [])
        for i, form in enumerate(forms):
            if form == "10-K":
                return {
                    "accession_number": accession_numbers[i],
                    "primary_document": primary_documents[i],
                    "filing_date": filing_dates[i],
                }
        return None

    def _fetch_filing_document_raw(self, cik: int, filing: dict) -> dict:
        """Raises on any failure -- fetch() turns that into a FetchFailure."""
        accession_no_dashes = filing["accession_number"].replace("-", "")
        url = f"{ARCHIVES_BASE}/{cik}/{accession_no_dashes}/{filing['primary_document']}"
        response = self._request("GET", url)
        return {
            "cik": cik,
            "accession_number": filing["accession_number"],
            "filing_date": filing["filing_date"],
            "document_url": url,
            "html": response.text,
        }
