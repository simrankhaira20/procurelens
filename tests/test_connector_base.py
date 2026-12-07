"""Unit tests for the shared connector interface -- retry/backoff, pacing, and
content-hash determinism. No network, no DB: HTTP is mocked and time.sleep is
patched to a no-op so retry tests run instantly instead of waiting out real backoff.
"""

import time
from typing import Iterator, Union
from unittest.mock import Mock

import pytest
import requests

import connectors.base as base_module
from connectors.base import BaseConnector, FetchFailure, RawRecord, RetryableHTTPError


class DummyConnector(BaseConnector):
    source_name = "dummy"

    def fetch(self, run_config: dict) -> Iterator[Union[RawRecord, FetchFailure]]:
        yield from []


@pytest.fixture
def connector(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    return DummyConnector()


def _response(status_code: int, headers: dict = None) -> Mock:
    resp = Mock(spec=requests.Response)
    resp.status_code = status_code
    resp.headers = headers or {}
    if status_code >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(f"{status_code} error")
    else:
        resp.raise_for_status.return_value = None
    return resp


def test_retries_on_500_then_succeeds(connector):
    connector.session.request = Mock(
        side_effect=[_response(500), _response(500), _response(200)]
    )
    result = connector._request("GET", "https://example.test/x")
    assert result.status_code == 200
    assert connector.session.request.call_count == 3


def test_does_not_retry_on_404(connector):
    connector.session.request = Mock(return_value=_response(404))
    with pytest.raises(requests.HTTPError):
        connector._request("GET", "https://example.test/x")
    assert connector.session.request.call_count == 1


def test_does_not_retry_on_401_or_403(connector):
    for code in (401, 403):
        connector.session.request = Mock(return_value=_response(code))
        with pytest.raises(requests.HTTPError):
            connector._request("GET", "https://example.test/x")
        assert connector.session.request.call_count == 1


def test_gives_up_after_max_attempts(connector):
    connector.session.request = Mock(return_value=_response(503))
    with pytest.raises(RetryableHTTPError):
        connector._request("GET", "https://example.test/x")
    assert connector.session.request.call_count == 5


def test_retries_on_connection_error_then_succeeds(connector):
    connector.session.request = Mock(
        side_effect=[requests.ConnectionError("refused"), requests.ConnectionError("refused"), _response(200)]
    )
    result = connector._request("GET", "https://example.test/x")
    assert result.status_code == 200
    assert connector.session.request.call_count == 3


def test_retries_on_timeout_then_succeeds(connector):
    connector.session.request = Mock(
        side_effect=[requests.Timeout("timed out"), _response(200)]
    )
    result = connector._request("GET", "https://example.test/x")
    assert result.status_code == 200
    assert connector.session.request.call_count == 2


def test_gives_up_after_max_attempts_on_persistent_connection_error(connector):
    connector.session.request = Mock(side_effect=requests.ConnectionError("refused"))
    with pytest.raises(requests.ConnectionError):
        connector._request("GET", "https://example.test/x")
    assert connector.session.request.call_count == 5


def test_honors_retry_after_header(monkeypatch, connector):
    sleep_calls = []
    monkeypatch.setattr(base_module.time, "sleep", lambda s: sleep_calls.append(s))
    connector.session.request = Mock(
        side_effect=[_response(429, headers={"Retry-After": "7"}), _response(200)]
    )
    connector._request("GET", "https://example.test/x")
    # First sleep_calls entry is from _pace() (interval=0 here, so none logged);
    # the retry wait itself should be exactly the server-specified 7 seconds.
    assert 7 in sleep_calls


def test_falls_back_to_exponential_backoff_without_retry_after(monkeypatch, connector):
    sleep_calls = []
    monkeypatch.setattr(base_module.time, "sleep", lambda s: sleep_calls.append(s))
    connector.session.request = Mock(side_effect=[_response(503), _response(200)])
    connector._request("GET", "https://example.test/x")
    # No Retry-After header -> the wait should NOT be a bare "7"-style server value;
    # exponential_jitter(initial=1) produces something in a small bounded range.
    assert sleep_calls
    assert all(0 <= s <= 30 for s in sleep_calls)


def test_pacing_is_respected_across_retry_attempts(monkeypatch):
    """Each retry calls _request fresh, so _pace() must run on every attempt,
    not just the first -- this is what makes rate-limit pacing survive retries."""
    monkeypatch.setattr(time, "sleep", lambda s: None)
    c = DummyConnector()
    c.min_request_interval_seconds = 0.1
    pace_calls = []
    original_pace = c._pace

    def spy_pace():
        pace_calls.append(1)
        original_pace()

    c._pace = spy_pace
    c.session.request = Mock(side_effect=[_response(500), _response(500), _response(200)])
    c._request("GET", "https://example.test/x")
    assert len(pace_calls) == 3  # once per attempt, including retries


def test_pacing_sleeps_when_called_too_soon(monkeypatch):
    sleep_calls = []
    monkeypatch.setattr(base_module.time, "sleep", lambda s: sleep_calls.append(s))
    c = DummyConnector()
    c.min_request_interval_seconds = 0.2
    c._last_request_at = time.monotonic()  # "a request just happened"
    c._pace()
    assert len(sleep_calls) == 1
    assert 0 < sleep_calls[0] <= 0.2


def test_pacing_does_not_sleep_when_disabled(monkeypatch):
    sleep_calls = []
    monkeypatch.setattr(base_module.time, "sleep", lambda s: sleep_calls.append(s))
    c = DummyConnector()
    c.min_request_interval_seconds = 0.0
    c._last_request_at = time.monotonic()
    c._pace()
    assert sleep_calls == []


def test_content_hash_is_stable_regardless_of_key_order():
    r1 = RawRecord(source_record_id="x", payload={"a": 1, "b": 2})
    r2 = RawRecord(source_record_id="x", payload={"b": 2, "a": 1})
    assert r1.content_hash == r2.content_hash


def test_content_hash_changes_when_payload_changes():
    r1 = RawRecord(source_record_id="x", payload={"amount": 100})
    r2 = RawRecord(source_record_id="x", payload={"amount": 200})
    assert r1.content_hash != r2.content_hash
