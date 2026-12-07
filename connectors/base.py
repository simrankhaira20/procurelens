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
from typing import Dict, Iterator

import requests
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

logger = logging.getLogger(__name__)


class RetryableHTTPError(Exception):
    """429 or 5xx -- worth retrying. Any other HTTPError (4xx) is not: it means the
    request itself was wrong and retrying it would just fail the same way."""

    def __init__(self, status_code: int, url: str):
        self.status_code = status_code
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
        retry=retry_if_exception_type(RetryableHTTPError),
        stop=stop_after_attempt(5),
        wait=wait_exponential_jitter(initial=1, max=30),
        reraise=True,
    )
    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        self._pace()
        timeout = kwargs.pop("timeout", 30)
        response = self.session.request(method, url, timeout=timeout, **kwargs)
        self._last_request_at = time.monotonic()
        if response.status_code == 429 or response.status_code >= 500:
            raise RetryableHTTPError(response.status_code, url)
        response.raise_for_status()
        return response

    @abstractmethod
    def fetch(self, run_config: dict) -> Iterator[RawRecord]:
        """Yield RawRecord objects for the given run configuration."""
        raise NotImplementedError
