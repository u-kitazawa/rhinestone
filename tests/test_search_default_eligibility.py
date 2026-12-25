"""Keep Providers that ignore an essential condition out of default results."""

from datetime import datetime

import pytest

from rhinestone.models import SearchQuery
from rhinestone.search import SearchCoordinator

from .test_area_search import AreaKnowledge, Searchable

_BBOX = (139.0, 35.0, 140.0, 36.0)


@pytest.mark.parametrize(
    ("conditions", "query", "skipped"),
    [
        ({"bbox", "time", "limit"}, SearchQuery(text="行政界", limit=1), {"text"}),
        ({"bbox", "limit"}, SearchQuery(text="避難所", area="神奈川県"), {"text"}),
        ({"text", "limit"}, SearchQuery(text="河川", bbox=_BBOX), {"bbox"}),
        ({"limit"}, SearchQuery(area="神奈川県", limit=1), {"area"}),
    ],
)
def test_default_search_skips_provider_ignoring_essential_condition(
    conditions: set[str], query: SearchQuery, skipped: set[str]
) -> None:
    source = Searchable("source", frozenset(conditions))

    results = SearchCoordinator((source,), AreaKnowledge()).search(query)

    assert source.queries == []
    assert results.keys() == ()
    assert results.executions == ()
    (diagnostic,) = results.diagnostics
    assert diagnostic.reason == "unsupported"
    assert diagnostic.detail == "not_searched"
    assert diagnostic.skipped_conditions == frozenset(skipped)


def test_explicit_selection_searches_despite_ignored_condition() -> None:
    source = Searchable("source", frozenset({"bbox", "limit"}))

    results = SearchCoordinator((source,)).search(
        SearchQuery(text="行政界", limit=1, providers=["source"])
    )

    assert source.queries == [SearchQuery(limit=1)]
    assert results.diagnostics[0].detail is None


def test_bbox_and_time_search_still_reaches_spatial_provider() -> None:
    source = Searchable("stac", frozenset({"bbox", "time", "limit"}))
    time = (datetime(2021, 2, 1), None)

    results = SearchCoordinator((source,)).search(
        SearchQuery(bbox=_BBOX, time=time, limit=1)
    )

    assert source.queries == [SearchQuery(bbox=_BBOX, time=time, limit=1)]
    assert results.diagnostics == ()


def test_ignored_time_does_not_skip_provider() -> None:
    source = Searchable("catalog", frozenset({"text", "limit"}))

    SearchCoordinator((source,)).search(
        SearchQuery(text="河川", time=(datetime(2021, 2, 1), None))
    )

    assert source.queries == [SearchQuery(text="河川")]
