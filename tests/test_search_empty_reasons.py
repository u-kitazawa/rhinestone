"""Distinguish why a search returned no, or fewer, deliveries."""

from collections.abc import Mapping
from typing import Any

import pytest

from rhinestone import Format, FormatPreset
from rhinestone.adapters.provider.ckan import CkanAdapter
from rhinestone.adapters.provider.geospatial_jp import GeospatialJpAdapter
from rhinestone.adapters.provider.search_ckan_jp import SearchCkanJpAdapter
from rhinestone.errors import ConfigValidationError
from rhinestone.models import SearchDiagnostic, SearchQuery
from rhinestone.search import SearchCoordinator


def transport(packages: list[dict[str, Any]], count: int | None = None):
    def get_json(url: str, params: Mapping[str, Any], headers: Any = None):
        start = params.get("start", 0)
        return {
            "success": True,
            "result": {
                "count": len(packages) if count is None else count,
                "results": packages[start:],
            },
        }

    return get_json


def dataset(*formats: str) -> dict[str, Any]:
    return {
        "id": "dataset",
        "title": "行政区域",
        "resources": [
            {
                "id": f"resource-{index}",
                "format": name,
                "url": f"https://example.org/{index}",
            }
            for index, name in enumerate(formats)
        ],
    }


def adapters(get_json: Any):
    return (
        CkanAdapter(get_json, endpoint="https://example.org"),
        GeospatialJpAdapter(get_json, endpoint="https://example.org"),
        SearchCkanJpAdapter(get_json=get_json),
    )


def reasons(results: Any) -> list[tuple[str, str | None, int | None]]:
    return [
        (item.reason, item.detail, item.excluded_count)
        for item in getattr(results, "diagnostics", ())
    ]


@pytest.mark.parametrize("index", range(3))
def test_empty_response_is_reported(index: int) -> None:
    results = adapters(transport([]))[index].search(SearchQuery(text="行政区域"))

    assert list(results) == []
    assert reasons(results) == [("empty_response", None, None)]


@pytest.mark.parametrize("index", range(3))
def test_format_exclusions_separate_unverified_candidates(index: int) -> None:
    adapter = adapters(transport([dataset("CSV", "ZIP", "URL", "PDF")]))[index]

    results = adapter.search(
        SearchQuery(text="行政区域", format=(FormatPreset.PYOGRIO,), limit=10)
    )

    excluded = {detail: count or 0 for _, detail, count in reasons(results)}
    assert {reason for reason, _, _ in reasons(results)} == {"format_excluded"}
    # CSV and PDF declare another format; ZIP and URL cannot be ruled out.
    assert sum(excluded.values()) == 4 - len(results)
    assert excluded["unverified_format"] == 2


@pytest.mark.parametrize("index", range(3))
def test_unlimited_search_reports_unread_pages(index: int) -> None:
    adapter = adapters(transport([dataset("GeoJSON")], count=500))[index]

    results = adapter.search(SearchQuery(text="行政区域"))

    assert len(results) == 1
    assert reasons(results) == [("partial_search", "first_page_only", None)]


def test_coordinator_post_filter_counts_exclusions() -> None:
    declared = CkanAdapter(
        transport([dataset("CSV", "ZIP")]), endpoint="https://example.org"
    ).search(SearchQuery())

    class LocalProvider:
        source_id = "local"
        searchable = True
        search_conditions = frozenset({"text", "limit"})
        required_search_conditions = frozenset[str]()
        area_text_fallback = False

        def search(self, query: SearchQuery):
            return tuple(declared)

        def load(self, reference: Any):
            raise AssertionError

    results = SearchCoordinator((LocalProvider(),)).search(
        SearchQuery(format=(Format.GEOJSON,))
    )

    assert list(results) == []
    assert reasons(results) == [
        ("format_excluded", "format_mismatch", 1),
        ("format_excluded", "unverified_format", 1),
    ]


@pytest.mark.parametrize("value", [-1, True, 1.5])
def test_excluded_count_is_validated(value: Any) -> None:
    with pytest.raises(ConfigValidationError):
        SearchDiagnostic("source", frozenset(), excluded_count=value)


class TableProvider:
    source_id = "local"
    searchable = True
    search_conditions = frozenset({"text", "format", "limit"})
    required_search_conditions = frozenset[str]()
    area_text_fallback = False

    def __init__(self, *formats: str) -> None:
        self._adapter = adapters(transport([dataset(*formats)]))[0]

    def search(self, query: SearchQuery):
        return self._adapter.search(query)

    def load(self, reference: Any):
        raise AssertionError


def coordinate(formats: tuple[str, ...], requested: Any) -> Any:
    return SearchCoordinator((TableProvider(*formats),)).search(
        SearchQuery(text="行政区域", format=(requested,), limit=10)
    )


def test_gis_search_without_candidates_offers_csv() -> None:
    results = coordinate(("CSV", "PDF"), FormatPreset.PYOGRIO)

    assert [item.format for item in results] == ["csv"]
    assert ("format_fallback", "csv", None) in reasons(results)
    assert [item.result_count for item in results.executions] == [1]


@pytest.mark.parametrize(
    ("formats", "requested", "expected"),
    [
        (("CSV", "GeoJSON"), FormatPreset.PYOGRIO, ["geojson"]),
        (("CSV",), Format.GEOJSON, []),
        (("PDF",), FormatPreset.PYOGRIO, []),
    ],
)
def test_csv_is_not_substituted_otherwise(
    formats: tuple[str, ...], requested: Any, expected: list[str]
) -> None:
    results = coordinate(formats, requested)

    assert [item.format for item in results] == expected
    assert "format_fallback" not in [reason for reason, _, _ in reasons(results)]
