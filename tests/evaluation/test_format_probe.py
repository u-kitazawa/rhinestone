"""No live requests. Model dataset-level indexing and resource-level MIME."""

from collections.abc import Mapping
from typing import Any

import pytest

from rhinestone.errors import ProviderMetadataError

from .format_probe import probe


@pytest.mark.parametrize("mixed", [False, True])
def test_missing_format_filter_only_recovers_unindexed_datasets(mixed: bool) -> None:
    csv = {"id": "csv", "format": "CSV", "url": "https://example.org/data.csv"}
    geo = {
        "id": "geo",
        "format": "",
        "mimetype": "application/geo+json",
        "url": "https://example.org/map",
    }
    datasets: list[dict[str, Any]] = [
        {"id": str(i), "resources": [csv]} for i in range(10)
    ]
    datasets.append({"id": "map", "resources": [csv, geo] if mixed else [geo]})
    calls: list[dict[str, Any]] = []

    def fetch(url: str, params: Mapping[str, Any]) -> dict[str, Any]:
        calls.append(dict(params))
        selected = datasets
        if "fq" in params:
            assert params["fq"] == "-res_format:[* TO *]"
            selected = [
                p for p in datasets if not any(r.get("format") for r in p["resources"])
            ]
        start = params.get("start", 0)
        return {
            "success": True,
            "result": {
                "count": len(selected),
                "results": selected[start : start + params["rows"]],
                "facets": {"facet_fields": {"res_format": ["CSV", 10]}},
            },
        }

    report = probe("人口 東京都", fetch, verify=True)
    assert report["partial"] and report["initial_count"] == 0
    assert report["calls"] == 2 and report["baseline"] == 1
    assert report["missing"] == int(mixed)
    assert report["candidates"] == int(not mixed)
    assert report["same_order"] is not mixed
    assert report["extra"] == 0
    assert calls == [
        calls[0],
        {**calls[0], "fq": "-res_format:[* TO *]"},
        {**calls[0], "start": 10},
    ]


def test_no_extra_request_if_search_is_complete() -> None:
    def fetch(url: str, params: Mapping[str, Any]) -> dict[str, Any]:
        return {"success": True, "result": {"count": 0, "results": []}}

    report = probe("人口", fetch, verify=True)
    assert not report["partial"]
    assert report["calls"] == 1 and report["same_order"]


def test_filter_failure_is_not_a_verified_zero() -> None:
    def fetch(url: str, params: Mapping[str, Any]) -> dict[str, Any]:
        if "fq" in params:
            raise OSError
        return {
            "success": True,
            "result": {
                "count": 11,
                "results": [{"id": "p", "resources": []}] * 10,
                "facets": {"facet_fields": {"res_format": ["CSV", 11]}},
            },
        }

    with pytest.raises(ProviderMetadataError):
        probe("人口", fetch, verify=True)


def test_failed_baseline_keeps_measurement_without_claiming_equivalence() -> None:
    def fetch(url: str, params: Mapping[str, Any]) -> dict[str, Any]:
        if "start" in params:
            raise OSError
        if "fq" in params:
            return {"success": True, "result": {"count": 0, "results": []}}
        return {
            "success": True,
            "result": {
                "count": 11,
                "results": [{"id": "p", "resources": []}] * 10,
                "facets": {"facet_fields": {"res_format": ["CSV", 11]}},
            },
        }

    report = probe("人口", fetch, verify=True)
    assert report["calls"] == 2
    assert report["verification_error"] == "ProviderMetadataError"
    assert "same_order" not in report and "missing" not in report
