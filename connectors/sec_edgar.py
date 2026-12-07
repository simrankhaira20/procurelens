"""SEC EDGAR connector. No API key, but SEC requires a descriptive User-Agent
(returns HTTP 403 without one) and enforces a 10 req/sec fair-access limit.

Two records per company: the filing history (submissions JSON) and the most
recent 10-K's actual document text. Both are preserved verbatim in
raw_records -- this connector only fetches and stores; chunking/embedding is
Day 4's job.
"""

import logging
from typing import Iterator, Optional

from config.settings import settings
from connectors.base import BaseConnector, RawRecord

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

    def fetch(self, run_config: dict) -> Iterator[RawRecord]:
        """run_config: {"ciks": [1336920, 1443646, ...]}"""
        for cik in run_config["ciks"]:
            submissions = self._fetch_submissions(cik)
            if submissions is None:
                continue
            yield RawRecord(source_record_id=f"CIK{cik}_submissions", payload=submissions)

            filing = self._most_recent_10k(submissions)
            if filing is None:
                logger.warning("no 10-K found in filing history for CIK=%s", cik)
                continue

            document = self._fetch_filing_document(cik, filing)
            if document is None:
                continue
            yield RawRecord(source_record_id=filing["accession_number"], payload=document)

    def _fetch_submissions(self, cik: int) -> Optional[dict]:
        try:
            response = self._request("GET", SUBMISSIONS_URL.format(cik=cik))
        except Exception:
            logger.warning("failed to fetch submissions for CIK=%s", cik, exc_info=True)
            return None
        try:
            return response.json()
        except ValueError:
            logger.warning("malformed JSON in submissions for CIK=%s", cik)
            return None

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

    def _fetch_filing_document(self, cik: int, filing: dict) -> Optional[dict]:
        accession_no_dashes = filing["accession_number"].replace("-", "")
        url = f"{ARCHIVES_BASE}/{cik}/{accession_no_dashes}/{filing['primary_document']}"
        try:
            response = self._request("GET", url)
        except Exception:
            logger.warning("failed to fetch 10-K document at %s", url, exc_info=True)
            return None
        return {
            "cik": cik,
            "accession_number": filing["accession_number"],
            "filing_date": filing["filing_date"],
            "document_url": url,
            "html": response.text,
        }
