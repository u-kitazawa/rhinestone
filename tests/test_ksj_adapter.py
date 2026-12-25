"""Discover National Land Numerical Information from the bundled listing."""

from types import SimpleNamespace
from typing import Any

import pytest

import rhinestone as rs
from rhinestone import Format, FormatPreset, Reference
from rhinestone.adapters.provider.ksj import KsjAdapter
from rhinestone.adapters.provider.ksj import adapter as ksj_module
from rhinestone.errors import ConfigValidationError, ResourceNotFoundError
from rhinestone.models import ProviderSearchResults, SearchQuery

_ENDPOINT = "https://nlftp.mlit.go.jp/ksj"
_BASE = _ENDPOINT + "/gml/data/"


def _file(
    code: str,
    area: str,
    year: int | None,
    name: str,
    format_name: str | None = None,
    layer: str | None = None,
):
    member = f"{layer or name}.shp" if format_name == "shapefile" else None
    uri = f"{_BASE}{name}.zip"
    return (code, area, year, f"{name}.zip", uri, format_name, member, layer)


def adapter() -> KsjAdapter:
    datasets = {
        "N03": {"title": "行政区域データ", "page": "p", "terms": "CC_BY_4.0 注意"},
        "W05": {"title": "河川データ", "page": "p", "terms": None},
    }
    files = (
        _file("N03", "大阪", 2023, "N03-2023_27", "shapefile"),
        _file("N03", "大阪", 2024, "N03-2024_27", "shapefile"),
        _file("N03", "全国", 2024, "N03-2024", "geojson"),
        _file("N03", "京都", 2024, "N03-2024_26", "shapefile"),
        _file("N03", "北海道", None, "N03_01"),
        _file("W05", "大阪", 2008, "W05-08_27"),
    )
    return KsjAdapter(_ENDPOINT, ksj_module.KsjIndex("2026-12-25", datasets, files))


def names(results: Any) -> list[str]:
    return [item.metadata.raw["file_name"] for item in results]


def test_area_search_orders_prefecture_before_national_and_newest_first() -> None:
    results = adapter().search(SearchQuery(text="行政区域", area="大阪府枚方市"))

    assert names(results) == ["N03-2024_27.zip", "N03-2023_27.zip", "N03-2024.zip"]
    first = results[0]
    assert first.title == "国土数値情報 行政区域データ 大阪 2024年"
    assert first.metadata.license == "CC_BY_4.0"
    assert first.format == "shapefile"
    assert first.uri == _BASE + "N03-2024_27.zip"
    assert first.access_plan is not None
    assert first.access_plan.options["entry_point"] == "N03-2024_27.shp"


@pytest.mark.parametrize(
    ("area", "expected"),
    [("北海道", ["N03_01.zip", "N03-2024.zip"]), ("どこか", ["N03-2024.zip"])],
)
def test_other_area_names(area: str, expected: list[str]) -> None:
    assert names(adapter().search(SearchQuery(area=area))) == expected


def test_text_matches_prefecture_name_and_year() -> None:
    results = adapter().search(SearchQuery(text="行政区域 大阪府 2023"))

    assert names(results) == ["N03-2023_27.zip"]
    assert results[0].metadata.license == "CC_BY_4.0"


def test_format_filter_reports_unverified_distributions() -> None:
    results = adapter().search(
        SearchQuery(area="大阪府", format=(FormatPreset.PYOGRIO,), limit=10)
    )

    assert "W05-08_27.zip" not in names(results)
    assert isinstance(results, ProviderSearchResults)
    (diagnostic,) = results.diagnostics
    assert (diagnostic.detail, diagnostic.excluded_count) == ("unverified_format", 1)


def test_undeclared_inner_format_stays_a_zip() -> None:
    (resource,) = adapter().search(SearchQuery(text="河川", format=(Format.ZIP,)))

    assert resource.format == "zip"
    assert resource.metadata.license is None


def test_limits() -> None:
    assert adapter().search(SearchQuery(limit=0)) == ()
    assert len(adapter().search(SearchQuery(limit=2))) == 2


def test_unlimited_search_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ksj_module, "_DEFAULT_LIMIT", 2)

    results = adapter().search(SearchQuery())

    assert len(results) == 2
    assert isinstance(results, ProviderSearchResults)
    assert results.diagnostics[0].detail == "first_page_only"


def test_load_round_trips_the_search_reference() -> None:
    source = adapter()
    found = source.search(SearchQuery(text="河川"))[0]

    loaded = source.load(found.reference)

    assert loaded.uri == found.uri
    with pytest.raises(ResourceNotFoundError):
        source.load(Reference("ksj", parameters={"resource_id": _BASE + "none.zip"}))


def test_unsupported_condition_is_rejected() -> None:
    with pytest.raises(ConfigValidationError):
        adapter().search(SearchQuery(bbox=(139.0, 35.0, 140.0, 36.0)))


def test_bundled_index_finds_osaka_boundaries_and_opens_them() -> None:
    results = rs.search(
        text="行政区域",
        area="大阪府枚方市",
        providers=[rs.ProviderId.KSJ],
        format=(FormatPreset.PYOGRIO,),
        limit=3,
    )
    newest = results[0]
    assert newest.title.startswith("国土数値情報 行政区域データ 大阪 ")
    opened: list[str] = []

    newest.open("pyogrio", runtime=SimpleNamespace(read_dataframe=opened.append))

    assert opened[0].startswith("/vsizip//vsicurl/" + newest.uri + "/")


@pytest.mark.parametrize("text", ["河川", "道路", "鉄道"])
def test_bundled_index_covers_other_data_types(text: str) -> None:
    assert rs.search(text=text, providers=[rs.ProviderId.KSJ], limit=1)


def test_utf8_layer_declares_its_encoding() -> None:
    datasets = {"N02": {"title": "鉄道データ", "page": "p", "terms": None}}
    files = (_file("N02", "全国", 2023, "N02-23", "shapefile", "UTF-8/Station"),)
    source = KsjAdapter(_ENDPOINT, ksj_module.KsjIndex("x", datasets, files))

    (resource,) = source.search(SearchQuery())

    assert resource.access_plan is not None
    assert resource.access_plan.options["encoding"] == "utf-8"


def test_layers_of_one_archive_are_separate_resources() -> None:
    datasets = {"N02": {"title": "鉄道データ", "page": "p", "terms": None}}
    files = tuple(
        _file("N02", "全国", 2023, "N02-23", "shapefile", layer)
        for layer in ("RailroadSection", "Station")
    )
    source = KsjAdapter(_ENDPOINT, ksj_module.KsjIndex("2026-12-25", datasets, files))

    results = source.search(SearchQuery(text="鉄道"))

    assert [item.title.rsplit(" ", 1)[1] for item in results] == [
        "RailroadSection",
        "Station",
    ]
    station = source.load(results[1].reference)
    assert station.access_plan is not None
    assert station.access_plan.options["entry_point"] == "Station.shp"


@pytest.mark.parametrize(
    ("code", "term"),
    [
        ("A27-2023", "学区"),
        ("A32-2023", "通学区域"),
        ("P14-2023", "保育所"),
        ("P20", "避難所"),
        ("S12-2024", "鉄道駅"),
    ],
)
def test_everyday_word_finds_the_dataset_that_covers_it(code: str, term: str) -> None:
    datasets = {code: {"title": "データ", "page": "p", "terms": None}}
    files = (_file(code, "全国", 2023, "x", "shapefile"),)
    source = KsjAdapter(_ENDPOINT, ksj_module.KsjIndex("x", datasets, files))

    assert len(source.search(SearchQuery(text=term))) == 1


def test_station_word_skips_railway_track_layers() -> None:
    datasets = {"N02-2025": {"title": "鉄道データ", "page": "p", "terms": None}}
    files = tuple(
        _file("N02-2025", "全国", 2023, "N02-23", "shapefile", layer)
        for layer in ("RailroadSection", "Station")
    )
    source = KsjAdapter(_ENDPOINT, ksj_module.KsjIndex("x", datasets, files))

    (station,) = source.search(SearchQuery(text="鉄道駅"))

    assert station.title.endswith("Station")


def test_municipal_layers_are_limited_to_the_requested_municipality() -> None:
    datasets = {"A29-2019": {"title": "用途地域データ", "page": "p", "terms": None}}
    files = tuple(
        _file("A29-2019", "愛知", 2019, "A29-19_23", "geojson", layer)
        for layer in ("愛知県名古屋市", "愛知県豊橋市")
    )
    source = KsjAdapter(_ENDPOINT, ksj_module.KsjIndex("x", datasets, files))

    (nagoya,) = source.search(SearchQuery(text="用途地域", area="愛知県名古屋市"))

    assert nagoya.title.endswith("愛知県名古屋市")
    assert len(source.search(SearchQuery(text="用途地域", area="愛知県"))) == 2
