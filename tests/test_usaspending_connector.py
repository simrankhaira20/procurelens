"""Unit tests for the USAspending connector's pagination and partial-failure
handling. HTTP is mocked at the _request level -- no network calls here."""

from unittest.mock import Mock

from connectors.usaspending import USASpendingConnector

DEMO_CONFIG = {
    "naics_codes": ["541512"],
    "award_type_codes": ["A", "B", "C", "D"],
    "time_period": {"start_date": "2022-10-01", "end_date": "2025-09-30"},
    "agencies": ["Department of Defense"],
    "max_awards_per_agency": 3,
    "sort": "Award Amount",
    "order": "desc",
}


def _search_response(ids, has_next):
    resp = Mock()
    resp.json.return_value = {
        "results": [{"generated_internal_id": i} for i in ids],
        "page_metadata": {"hasNext": has_next},
    }
    return resp


def _detail_response(payload):
    resp = Mock()
    resp.json.return_value = payload
    return resp


def test_fetch_paginates_across_search_pages():
    # fetch() consumes the search generator lazily, so calls interleave:
    # search page 1 -> detail(AWD-1) -> detail(AWD-2) -> search page 2 -> detail(AWD-3).
    connector = USASpendingConnector()
    connector._request = Mock(
        side_effect=[
            _search_response(["AWD-1", "AWD-2"], has_next=True),
            _detail_response({"id": "AWD-1"}),
            _detail_response({"id": "AWD-2"}),
            _search_response(["AWD-3"], has_next=False),
            _detail_response({"id": "AWD-3"}),
        ]
    )
    records = list(connector.fetch(DEMO_CONFIG))
    assert [r.source_record_id for r in records] == ["AWD-1", "AWD-2", "AWD-3"]
    assert [r.payload for r in records] == [{"id": "AWD-1"}, {"id": "AWD-2"}, {"id": "AWD-3"}]


def test_fetch_stops_at_max_awards_per_agency_without_extra_requests():
    connector = USASpendingConnector()
    # Server claims more pages exist (hasNext=True), but we've already hit the cap.
    connector._request = Mock(
        side_effect=[
            _search_response(["AWD-1", "AWD-2", "AWD-3"], has_next=True),
            _detail_response({"id": "AWD-1"}),
            _detail_response({"id": "AWD-2"}),
            _detail_response({"id": "AWD-3"}),
        ]
    )
    records = list(connector.fetch(DEMO_CONFIG))
    assert len(records) == 3
    # 1 search call + 3 detail calls = 4; a second search page would make it 5.
    assert connector._request.call_count == 4


def test_failed_detail_fetch_is_skipped_not_fatal():
    connector = USASpendingConnector()
    connector._request = Mock(
        side_effect=[
            _search_response(["AWD-1", "AWD-2"], has_next=False),
            Exception("network blip"),
            _detail_response({"id": "AWD-2"}),
        ]
    )
    records = list(connector.fetch(DEMO_CONFIG))
    assert [r.source_record_id for r in records] == ["AWD-2"]


def test_duplicate_ids_within_a_run_are_not_double_fetched():
    connector = USASpendingConnector()
    connector._request = Mock(
        side_effect=[
            _search_response(["AWD-1", "AWD-1"], has_next=False),
            _detail_response({"id": "AWD-1"}),
        ]
    )
    records = list(connector.fetch(DEMO_CONFIG))
    assert len(records) == 1


def test_search_request_includes_sort_field_in_fields():
    """USAspending's API 400s if `sort` isn't also listed in `fields` -- caught by
    a real smoke run against the live API, not by mocks alone. Locking it in."""
    connector = USASpendingConnector()
    connector._request = Mock(
        side_effect=[
            _search_response(["AWD-1"], has_next=False),
            _detail_response({"id": "AWD-1"}),
        ]
    )
    list(connector.fetch(DEMO_CONFIG))
    _, kwargs = connector._request.call_args_list[0]
    body = kwargs["json"]
    assert body["sort"] in body["fields"]
