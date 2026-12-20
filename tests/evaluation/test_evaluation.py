"""Offline contracts for the live evaluation and the explicit layer probe."""

from importlib import import_module
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest

import rhinestone as rs
from rhinestone.errors import ResourceAccessError
from rhinestone.models import SearchDiagnostic, SearchQuery

from .__main__ import RASTERS, Row, evaluate, queries, scenarios, summary, vector_review


def test_scenario_contract() -> None:
    cases = scenarios()
    assert len(cases) == len({c["id"] for c in cases}) == 30
    assert sum(len(queries(c)) for c in cases) == 57
    for case in cases:
        assert all(
            case[k].strip()
            for k in ("area", "text", "expected", "alternative", "geometry")
        )
        if case["geometry"] not in RASTERS:
            west, south, east, north = map(float, case["bbox"].split())
            assert west < east and south < north
            assert set(case["geometry"].split("|")) <= {
                "Point",
                "LineString",
                "Polygon",
            }
        for q in queries(case):
            assert SearchQuery(**q).limit == 10


def test_region_shape_and_topic_are_distinct() -> None:
    park, river = scenarios()[:2]
    known = "d94a1299-e0fb-4c9a-9a9f-aac7dcb97763"
    assert vector_review(park, known, True, [139.9, 36.9, 140.0, 37.0]) is True
    assert vector_review(park, known, True, [139.0, 35.0, 139.0, 35.0]) is False
    assert vector_review(park, known, True, None) is None
    assert vector_review(river, None, False, [139.6, 35.4, 139.6, 35.4]) is False
    assert vector_review(river, None, True, [139.6, 35.4, 139.6, 35.4]) is None


def test_provider_failure_is_not_a_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    case = scenarios()[0]
    q = queries(case)[0]
    failure = SearchDiagnostic(
        q["providers"][0], frozenset(), reason="provider_failure"
    )
    responses = iter([rs.SearchResults({}), rs.SearchResults({}, [failure])])

    def search(**kwargs: Any) -> rs.SearchResults:
        assert kwargs == q
        return next(responses)

    monkeypatch.setattr(rs, "search", search)
    runs = [evaluate(case, q, []) for _ in range(3)]
    assert [r["status"] for r in runs] == ["empty", "provider_failure", "search_error"]
    assert summary(runs)["hit_at_10"] == {"hit": 0, "miss": 1, "unknown": 2}
    assert summary(runs)["median_s"] == runs[0]["seconds"]


def test_unreviewed_and_failed_reads_are_not_correct() -> None:
    def result(verdict: bool | None) -> Row:
        return {
            "review": verdict,
            "read": "error" if verdict is None else "ok",
            "format": "kml",
        }

    runs: list[Row] = [
        {"status": "ok", "seconds": n, "results": [result(v) for v in values]}
        for n, values in enumerate(((False, True), (False, None), (False,)), 1)
    ]
    report = summary(runs)
    assert report["hit_at_10"] == {"hit": 1, "miss": 1, "unknown": 1}
    assert (report["matched"], report["rejected"], report["unjudged"]) == (1, 3, 1)
    assert report["formats"]["kml"] == {"ok": 4, "error": 1}
    assert (report["median_s"], report["p95_s"]) == (2, 3)


@pytest.mark.parametrize("archive", [False, True], ids=["gpkg", "zip"])
def test_explicit_layer(tmp_path: Path, archive: bool) -> None:
    """Compare native reads with the same two-layer file via Rhinestone (#304)."""
    pytest.importorskip("geopandas")
    pytest.importorskip("pyogrio")
    gpd = import_module("geopandas")
    runtime = import_module("pyogrio")
    path = tmp_path / "parks.gpkg"
    for layer, size in (("sports", 5), ("urban", 10)):
        frame = gpd.GeoDataFrame(
            {"kind": [layer] * size},
            geometry=gpd.points_from_xy([140] * size, [37] * size),
            crs=4326,
        )
        runtime.write_dataframe(frame, str(path), layer=layer)
    options: Row = {"encoding": "UTF-8"}
    uri = str(path)
    if archive:
        uri = str(tmp_path / "parks.zip")
        with ZipFile(uri, "w") as z:
            z.write(path, path.name)
        options.update(archive="zip", entry_point=path.name)
    direct = f"/vsizip/{uri}/{path.name}" if archive else uri
    expected = runtime.read_dataframe(direct, layer="urban")
    assert expected["kind"].tolist() == ["urban"] * 10
    app = rs.configure(catalog=rs.Catalog(()))

    def read(**selection: str) -> Any:
        plan = rs.AccessPlan(
            kind="file", uri=uri, format="gpkg", options={**options, **selection}
        )
        return app.open(plan, "pyogrio", runtime=runtime)

    assert read(layer="urban").equals(expected)
    assert read()["kind"].tolist() == ["sports"] * 5
    with pytest.raises(ResourceAccessError):
        read(layer="missing")


def test_cannot_score_unread_candidate_as_hit() -> None:
    with pytest.raises(ValueError, match="successfully read"):
        summary([{"results": [{"review": True, "read": "skipped"}]}])


def test_search_only_never_opens_results(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = rs.configure(
        catalog=rs.Catalog(
            (
                rs.Provider(
                    "local",
                    "static",
                    {
                        "items": {
                            "parks": {
                                "candidates": [
                                    {
                                        "uri": "https://example.org/parks.geojson?token=private",
                                        "format": "geojson",
                                    }
                                ],
                                "metadata": {"title": "parks"},
                            }
                        }
                    },
                ),
            )
        )
    ).search(text="parks")
    assert len(resource) == 1

    def search(**kwargs: Any) -> rs.SearchResults:
        return resource

    monkeypatch.setattr(rs, "search", search)
    case = scenarios()[0]
    run = evaluate(case, queries(case)[0], ["other.example.org"])
    assert run["results"][0]["read"] == "skipped"
    assert "private" not in str(run)


def test_weekly_comparison(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from .__main__ import main
    from .compare import read, render

    path = tmp_path / "report.jsonl"

    def search(**kwargs: Any) -> rs.SearchResults:
        return rs.SearchResults({})

    monkeypatch.setattr(rs, "search", search)
    monkeypatch.setattr(sys, "argv", ["evaluation", str(path), "--public"])
    main()
    runs = read(path)
    assert len(runs) == 57
    assert "前回の記録がない" in render(runs, [])
    for run in runs:
        run["seconds"] = 2
    old = [dict(run, seconds=3) for run in runs]
    old[0]["status"] = "provider_failure"
    delta = render(runs, old)
    assert "| 中央値(s) | 2.00 (-1.00)" in delta
    assert "| 正常0件 | 57 (+1)" in delta
    assert "| 検索障害等 | 0 (-1)" in delta
    old[0]["hosts"] = ["another.example"]
    assert "比較を省略" in render(runs, old)


def test_partial_search_is_timed_but_not_a_miss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from .compare import metrics

    case = scenarios()[0]
    q = queries(case)[1]
    diag = SearchDiagnostic(q["providers"][0], frozenset(), reason="partial_search")

    def partial(**kwargs: Any) -> rs.SearchResults:
        return rs.SearchResults({}, [diag])

    monkeypatch.setattr(rs, "search", partial)
    run = evaluate(case, q, [])
    report = metrics([run])
    assert report["部分検索"] == report["判定保留"] == 1
    assert report["検索障害等"] == report["正常0件"] == 0
    assert report["中央値(s)"] == run["seconds"]
