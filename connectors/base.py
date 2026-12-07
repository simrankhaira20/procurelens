"""Shared connector interface: every source (USAspending, SEC EDGAR, ...) implements
`fetch()` and gets retry/backoff + pacing for free. Deliberately small -- one base
class, no plugin registry, no config DSL.
"""

import hashlib
import json
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Dict, Iterator, Optional, Union

import requests
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

logger = logging.getLogger(__name__)


class RetryableHTTPError(Exception):
    """429 or 5xx -- worth retrying. Any other HTTPError (4xx) is not: it means the
    request itself was wrong and retrying it would just fail the same way."""

    def __init__(self, status_code: int, url: str, retry_after: Optional[float] = None):
        self.status_code = status_code
        self.retry_after = retry_after
        super().__init__(f"HTTP {status_code} from {url}")


@dataclass
class RawRecord:
    """One record as fetched from a source, before any transformation."""

    source_record_id: str
    payload: Dict

    @property
    def content_hash(self) -> str:
        canonical = json.dumps(self.payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class FetchFailure:
    """Yielded by a connector's fetch() instead of a RawRecord when fetching a
    specific record failed outright (exhausted retries, bad response, etc.) --
    not when a record is legitimately absent (e.g. a company with no 10-K on
    file is not a failure; see each connector for that distinction).

    This is what lets ingest_runner count and report connector-level failures
    that happen *during* fetch(), as opposed to failures storing a record
    that was already successfully fetched.
    """

    source_record_id: str
    error: str


_exponential_jitter_wait = wait_exponential_jitter(initial=1, max=30)


def _wait_strategy(retry_state):
    """Honor Retry-After from a 429/503 when the server sent one; otherwise
    fall back to bounded exponential backoff with jitter."""
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    if isinstance(exc, RetryableHTTPError) and exc.retry_after is not None:
        return exc.retry_after
    return _exponential_jitter_wait(retry_state)


class BaseConnector(ABC):
    source_name: str = "base"
    # Subclasses set a real pace if the source needs one (SEC EDGAR: 10 req/sec -> 0.1s+).
    min_request_interval_seconds: float = 0.0

    def __init__(self):
        self.session = requests.Session()
        self._last_request_at: float = 0.0

    def _pace(self) -> None:
        if self.min_request_interval_seconds <= 0:
            return
        elapsed = time.monotonic() - self._last_request_at
        wait = self.min_request_interval_seconds - elapsed
        if wait > 0:
            time.sleep(wait)

    @retry(
        # 429/5xx (via RetryableHTTPError) and transient network failures are
        # retried; any other HTTPError (401/403/404/...) is not -- retrying a
        # permanently-wrong request just fails the same way again.
        retry=retry_if_exception_type((RetryableHTTPError, requests.ConnectionError, requests.Timeout)),
        stop=stop_after_attempt(5),
        wait=_wait_strategy,
        reraise=True,
    )
    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        # _pace() runs on every attempt, including retries -- each retry calls
        # this method fresh, so rate-limit pacing is respected across the
        # whole retry sequence, not just the first attempt.
        self._pace()
        timeout = kwargs.pop("timeout", 30)
        response = self.session.request(method, url, timeout=timeout, **kwargs)
        self._last_request_at = time.monotonic()
        if response.status_code == 429 or response.status_code >= 500:
            retry_after_header = response.headers.get("Retry-After")
            retry_after = float(retry_after_header) if retry_after_header else None
            raise RetryableHTTPError(response.status_code, url, retry_after=retry_after)
        response.raise_for_status()
        return response

    @abstractmethod
    def fetch(self, run_config: dict) -> Iterator[Union[RawRecord, FetchFailure]]:
        """Yield RawRecord for each successfully fetched record, or
        FetchFailure for a record whose fetch failed outright."""
        raise NotImplementedError
