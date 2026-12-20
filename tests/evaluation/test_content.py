"""Check the live scoring rules with small offline fixtures."""

from typing import Any
from unittest.mock import Mock

import pytest

from . import content
from .__main__ import inspect_content, scenarios
from .audit import audit


def score(
    case_id: str, identifier: str, frame: Any, dataset: str = "unknown"
) -> dict[str, Any]:
    resource = Mock()
    resource.provenance.resource_identifier = identifier
    resource.provenance.dataset_identifier = dataset
    resource.open.return_value = frame
    case = next(c for c in scenarios() if c["id"] == case_id)
    return inspect_content(resource, {}, case, runtime=Mock())


def test_farm_requires_parcels_and_local_codes() -> None:
    gpd = pytest.importorskip("geopandas")
    geometry = gpd.GeoSeries.from_wkt(
        ["POLYGON ((139 37,139 37.1,139.1 37,139 37))"], crs=4326
    )
    frame = gpd.GeoDataFrame(
        {"JISCODE": ["15100"], "ID": ["1"], "CITY": ["新潟市"], "KOUCHI": ["田"]},
        geometry=geometry,
    )

    def check() -> Any:
        return score("farm", "one", frame, content.NIIGATA_PARCELS)["review"]

    assert check() is True
    assert score("farm", "one", frame)["review"] is None
    frame["KOUCHI"] = ["林"]
    assert check() is None
    frame["KOUCHI"] = ["畑"]
    frame["JISCODE"] = ["16100"]
    assert check() is None
    frame["JISCODE"] = ["15100"]
    frame.geometry = frame.geometry.translate(xoff=5)
    assert check() is False


def test_park_address_and_explicit_subset() -> None:
    gpd = pytest.importorskip("geopandas")
    frame = gpd.GeoDataFrame(
        {
            "所在地都道府県名": ["栃木県"] * 2,
            "所在地市区町村名": ["那須塩原市", "大田原市"],
            "公園名": ["市内", "市外"],
            "公園種別": [5, 5],
        },
        geometry=gpd.points_from_xy([140, 140.2], [37, 36.9]),
        crs=4326,
    )
    item = score("park", content.TOCHIGI_PARKS, frame)
    assert item["review"] is True and item["evidence_rows"] == 1
    frame["所在地市区町村名"] = ["大田原市", "那須塩原市"]
    assert score("park", content.TOCHIGI_PARKS, frame)["review"] is None
    other = next(iter(content.OTAWARA_PARKS))
    frame["______"] = ["栃木県大田原市A", None]
    assert score("park", other, frame)["review"] is None
    frame["______"] = ["栃木県大田原市A", "栃木県大田原市B"]
    assert score("park", other, frame)["review"] is False


def test_library_requires_category_manager_and_name() -> None:
    gpd = pytest.importorskip("geopandas")
    frame = gpd.GeoDataFrame(
        {
            "名称": ["千代田区立千代田図書館", "資料館"],
            "公共施設小分類": ["03003", "03001"],
            "管理者コード": [3, 3],
            "行政区域コード": ["13101"] * 2,
        },
        geometry=gpd.points_from_xy([139.75, 139.8], [35.7, 35.7]),
        crs=4326,
    )
    identifier = next(iter(content.TOKYO_FACILITIES))
    item = score("library", identifier, frame)
    assert item["review"] is True and item["evidence_rows"] == 1
    for field, value in [
        ("管理者コード", 4),
        ("公共施設小分類", "03001"),
        ("名称", "図書館駐車場"),
        ("行政区域コード", "14101"),
    ]:
        assert (
            score("library", identifier, frame.assign(**{field: value}))["review"]
            is None
        )


def test_bridge_register_and_contract_are_distinct() -> None:
    gpd = pytest.importorskip("geopandas")
    frame = gpd.GeoDataFrame(
        {"橋梁名": ["A橋", "B橋（市道に移行）"], "路線名": ["県道", None]},
        geometry=gpd.points_from_xy([138, 138.1], [35, 35]),
        crs=4326,
    )
    assert score("bridge", content.PREFECTURAL_BRIDGES, frame)["review"] is True
    frame.loc[1, "橋梁名"] = "B橋"
    assert score("bridge", content.PREFECTURAL_BRIDGES, frame)["review"] is None
    project = gpd.GeoDataFrame(
        {
            "工事名称": ["A橋点検"],
            "発注機関名": ["県"],
            "工事内容": ["点検"],
            "都道府県名": ["静岡県"],
        },
        geometry=frame.geometry.iloc[:1],
    )
    identifier = next(iter(content.CONSTRUCTION_PROJECTS))
    assert score("bridge", identifier, project)["review"] is False
    assert score("bridge", "different", project)["review"] is None
    assert score("bridge", identifier, project.assign(橋梁名="A橋"))["review"] is None
    national = project.assign(
        道路橋名="A橋", 路線名="国道", 市区町村名="静岡市", 橋長=10
    )
    assert score("bridge", content.NATIONAL_BRIDGES, national)["review"] is True


def test_index_is_not_a_forest() -> None:
    gpd = pytest.importorskip("geopandas")
    frame = gpd.GeoDataFrame(
        {
            "図郭名": ["07GD1"],
            "図郭番": ["07GD"],
            "Id": [0],
            "X": [1],
            "Y": [2],
            "layer": ["map"],
            "path": ["private"],
        },
        geometry=gpd.GeoSeries.from_wkt(
            ["POLYGON ((137 36,137 36.1,137.1 36,137 36))"], crs=4326
        ),
    )
    item = score("forest", content.FOREST_INDEX, frame)
    assert item["review"] is False
    assert (
        score("forest", content.FOREST_INDEX, frame.assign(樹種="杉"))["review"] is None
    )
    result = audit(
        [
            {
                "case": {"id": "forest"},
                "provider": "p",
                "results": [
                    dict(item, read="ok", rank=1, resource=content.FOREST_INDEX)
                ],
            }
        ]
    )
    assert result["decisions"][0]["reason"] == "map_sheet_index"
    assert "private" not in str(result)
