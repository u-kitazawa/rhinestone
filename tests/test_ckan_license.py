"""Keep the license a CKAN dataset declares, including custom ones."""

from collections.abc import Mapping
from typing import Any

import pytest

from rhinestone.adapters.provider.ckan import CkanAdapter
from rhinestone.adapters.provider.geospatial_jp import GeospatialJpAdapter
from rhinestone.adapters.provider.search_ckan_jp import SearchCkanJpAdapter
from rhinestone.models import SearchQuery


def search(index: int, fields: dict[str, Any]) -> Any:
    package = {
        "id": "dataset",
        "title": "行政区域",
        "resources": [
            {"id": "r", "format": "GeoJSON", "url": "https://example.org/a.geojson"}
        ],
        **fields,
    }

    def get_json(url: str, params: Mapping[str, Any], headers: Any = None):
        return {"success": True, "result": {"count": 1, "results": [package]}}

    adapter = (
        CkanAdapter(get_json, endpoint="https://example.org"),
        GeospatialJpAdapter(get_json, endpoint="https://example.org"),
        SearchCkanJpAdapter(get_json=get_json),
    )[index]
    (resource,) = adapter.search(SearchQuery(text="行政区域"))
    return resource


@pytest.mark.parametrize("index", range(3))
@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"license_title": "独自利用規約", "license_id": "custom"}, "独自利用規約"),
        ({"license_title": "CC BY 4.0"}, "CC BY 4.0"),
        ({"license_title": " ", "license_id": "custom-terms"}, "custom-terms"),
        ({"license_id": "notspecified"}, None),
        ({"license_title": None, "license_id": 1}, None),
        ({}, None),
    ],
)
def test_search_keeps_declared_license(
    index: int, fields: dict[str, Any], expected: str | None
) -> None:
    resource = search(index, {**fields, "license_url": "https://example.org/terms"})

    assert resource.metadata.license == expected
    assert resource.metadata.raw["license_url"] == "https://example.org/terms"
