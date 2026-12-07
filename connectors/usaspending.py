"""USAspending connector. No auth required. Two-step fetch per award, because the
search endpoint only returns a flat row -- the full object (ceiling value, obligated
value, period of performance, recipient UEI, ...) lives at the award detail endpoint:

  1. spending_by_award (paginated search)      -> award IDs, sorted by value desc
  2. awards/<generated_internal_id>/ (detail)   -> the full payload we actually store
"""

import logging
from typing import Iterator, Optional, Set

from connectors.base import BaseConnector, RawRecord

logger = logging.getLogger(__name__)

BASE_URL = "https://api.usaspending.gov/api/v2"
SEARCH_PAGE_SIZE = 100


class USASpendingConnector(BaseConnector):
    source_name = "usaspending"
    # USAspending publishes no hard rate limit, but self-throttling is still the
    # responsible default for a public API with no auth gate.
    min_request_interval_seconds = 0.1

    def fetch(self, run_config: dict) -> Iterator[RawRecord]:
        naics_codes = run_config["naics_codes"]
        award_type_codes = run_config["award_type_codes"]
        time_period = run_config["time_period"]
        max_per_agency = run_config["max_awards_per_agency"]
        sort = run_config.get("sort", "Award Amount")
        order = run_config.get("order", "desc")

        for agency_name in run_config["agencies"]:
            logger.info("fetching award IDs for agency=%s", agency_name)
            seen_ids: Set[str] = set()
            for award_id in self._search_award_ids(
                agency_name, naics_codes, award_type_codes, time_period, max_per_agency, sort, order
            ):
                if award_id in seen_ids:
                    continue
                seen_ids.add(award_id)
                detail = self._fetch_award_detail(award_id)
                if detail is None:
                    continue  # already logged; counted as a failure by the caller
                yield RawRecord(source_record_id=award_id, payload=detail)
            logger.info("agency=%s: %d award IDs resolved", agency_name, len(seen_ids))

    def _search_award_ids(
        self, agency_name, naics_codes, award_type_codes, time_period, max_total, sort, order
    ) -> Iterator[str]:
        page = 1
        fetched = 0
        while fetched < max_total:
            page_limit = min(SEARCH_PAGE_SIZE, max_total - fetched)
            body = {
                "filters": {
                    "award_type_codes": award_type_codes,
                    "time_period": [time_period],
                    "naics_codes": {"require": naics_codes},
                    "agencies": [{"type": "awarding", "tier": "toptier", "name": agency_name}],
                },
                # USAspending rejects the request if `sort` isn't also in `fields`.
                "fields": ["Award ID", sort] if sort != "Award ID" else ["Award ID"],
                "page": page,
                "limit": page_limit,
                "sort": sort,
                "order": order,
            }
            response = self._request("POST", f"{BASE_URL}/search/spending_by_award/", json=body)
            data = response.json()
            results = data.get("results", [])
            if not results:
                break
            for row in results:
                award_id = row.get("generated_internal_id")
                if award_id:
                    yield award_id
                    fetched += 1
                    if fetched >= max_total:
                        return
            if not data.get("page_metadata", {}).get("hasNext"):
                break
            page += 1

    def _fetch_award_detail(self, award_id: str) -> Optional[dict]:
        try:
            response = self._request("GET", f"{BASE_URL}/awards/{award_id}/")
        except Exception:
            logger.warning("failed to fetch award detail for %s", award_id, exc_info=True)
            return None
        try:
            return response.json()
        except ValueError:
            logger.warning("malformed JSON in award detail for %s", award_id)
            return None
