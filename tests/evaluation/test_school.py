"""Offline replay of the observed school miss and the two independent controls."""

import json
from collections.abc import Mapping
from typing import Any

import pytest

import rhinestone._http as http  # pyright: ignore[reportPrivateUsage]

from . import school
from .__main__ import Row, queries, scenarios


def test_sapporo_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    case = next(c for c in scenarios() if c["id"] == "school")
    original = queries(case)
    assert len(original) == 2 and all(
        q["text"] == "小学校" and q["area"] == "札幌市" and q["limit"] == 10
        for q in original
    )

    def request(url: str, params: Mapping[str, Any], headers: Any = None) -> Row:
        assert "package_search" in url
        packages: list[Row] = []
        if "geospatial.jp" in url:
            assert "*学校*" in params["q"] or "*小学校*" in params["q"]
            packages.append(
                {
                    "id": "links",
                    "title": "小学校",
                    "area": "全国",
                    "resources": [
                        {"id": "other", "format": "URL", "url": "https://example.org/"}
                    ],
                }
            )
            if "*学校*" in params["q"]:
                packages.append(
                    {
                        "id": school.DATASET,
                        "title": "学校",
                        "area": "北海道",
                        "resources": [
                            {
                                "id": school.RESOURCE,
                                "format": "GeoJSON",
                                "url": "https://example.org/schools.geojson",
                            }
                        ],
                    }
                )
        return {
            "success": True,
            "result": {"count": len(packages), "results": packages},
        }

    monkeypatch.setattr(http, "get_json", request)
    runs = school.measure()
    assert len(runs) == 8
    assert [r["count"] for r in runs[:4]] == [0, 1, 1, 2]
    assert [r["target_rank"] for r in runs[:4]] == [None, None, 1, 1]
    assert [r["target_found"] for r in runs] == [
        False,
        False,
        True,
        True,
        False,
        False,
        False,
        False,
    ]
    for query, block in zip(original, (runs[:4], runs[4:])):
        assert [r["query"] for r in block] == [
            dict(query, text=word)
            if filtered
            else {k: v for k, v in dict(query, text=word).items() if k != "format"}
            for word in ("小学校", "学校")
            for filtered in (True, False)
        ]
    assert "example.org" not in json.dumps(runs)


def test_reuse_baseline_and_preserve_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    case = next(c for c in scenarios() if c["id"] == "school")

    def failed(case: Row, query: Row, hosts: list[str]) -> Row:
        return dict(
            case=case,
            provider=query["providers"][0],
            query=query,
            seconds=1,
            status="search_error",
            error="TimeoutError",
            results=[],
        )

    baseline = [failed(case, q, []) for q in queries(case)]
    calls: list[Row] = []

    def partial(case: Row, query: Row, hosts: list[str]) -> Row:
        calls.append(query)
        return dict(
            failed(case, query, hosts),
            status="partial_search",
            results=[
                dict(
                    dataset="different",
                    resource=school.RESOURCE,
                    rank=1,
                    format="geojson",
                )
            ],
        )

    monkeypatch.setattr(school, "evaluate", partial)
    runs = school.measure(json.loads(json.dumps(baseline)))
    assert len(calls) == 6 and runs[0]["status"] == runs[4]["status"] == "search_error"
    assert all(r["target_rank"] is None and r["target_found"] is None for r in runs)


def test_sapporo_elementary_points() -> None:
    gpd = pytest.importorskip("geopandas")
    case = next(c for c in scenarios() if c["id"] == "school")
    frame = gpd.GeoDataFrame(
        {
            "行政区域コード": ["01101", "01110", "01111", "01102", "01102", "01102"],
            "学校分類": ["16001", "16001", "16001", "16007", "16001", "16001"],
            "名称": [
                "小学校分校",
                "北小学校",
                "南小学校",
                "小学校附属大学",
                "高校",
                "東小学校",
            ],
        },
        geometry=gpd.points_from_xy([141.3] * 5 + [142], [43] * 6),
        crs=4326,
    )
    assert school.elementary_points(frame.to_crs(3857), case) == 2
    assert school.elementary_points(frame.iloc[2:], case) == 0
