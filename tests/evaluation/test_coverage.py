"""Offline checks for the distribution audit."""

from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest

from . import distributions
from .__main__ import confirmed_parks
from .audit import audit
from .distributions import HOST, LIMIT, download, exclusion


def test_public_audit() -> None:
    runs: list[dict[str, Any]] = [
        {
            "provider": "catalog",
            "case": {"id": "park"},
            "hosts": [],
            "results": [
                {"read": "skipped", "host": HOST},
                {"read": "skipped", "host": HOST, "skip_reason": "too_large"},
                {"read": "ok", "resource": "a", "rank": 3, "review": None},
                {
                    "read": "ok",
                    "resource": "b",
                    "rank": 4,
                    "review": False,
                    "asset": "DSM",
                    "valid_pixels": 0,
                },
            ],
        }
    ]
    report = audit(runs)
    assert sum(row["count"] for row in report["coverage"]) == 4
    assert {row["reason"] for row in report["coverage"]} == {
        "",
        "too_large",
        "host_not_allowed",
    }
    assert [i["resource"] for i in report["manual_review"]] == ["a"]
    assert report["decisions"][0]["reason"] == "raster_asset_and_pixels"


def test_catalog_scope() -> None:
    url = urlsplit(
        f"https://{HOST}/ckan/dataset/a/resource/9acb8fe5-0665-4146-ba77-847d02cd9e4e/download/c.geojson"
    )
    for license_id in (None, "CC-BY", "ogl", "ol"):
        assert exclusion(url, "geojson", {"license_id": license_id}) is None
    terms = {"license_agreement": "独自利用規約", "restriction": "出典明記・再配布不可"}
    assert exclusion(url, "geojson", terms) is None
    assert exclusion(url, "geojson", {"private": True}) == "access_restricted"
    assert exclusion(url, "geojson", {"charge": "有償"}) == "access_restricted"
    assert exclusion(url, "gpkg", {}) == "format_mismatch"
    assert exclusion(url._replace(query="x"), "geojson", {}) == "not_direct"
    assert (
        exclusion(
            url._replace(path="/ckan/dataset/a/download/c.geojson"), "geojson", {}
        )
        == "not_direct"
    )
    assert exclusion(url._replace(netloc="x"), "geojson", {}) == "outside_catalog"


def test_download_limits() -> None:
    with (
        patch.object(distributions, "HTTPSConnection") as connect,
        patch.object(distributions, "sleep"),
    ):
        response = connect.return_value.getresponse.return_value
        response.status = 403
        with pytest.raises(distributions.DownloadError, match="HTTP 403"):
            download("/公園.geojson")
        assert (
            connect.return_value.request.call_args.args[1]
            == "/%E5%85%AC%E5%9C%92.geojson"
        )
        response.status = 302
        assert download("/a") == (b"", "redirect")
        response.status = 200
        response.length = LIMIT + 1
        assert download("/a") == (b"", "too_large")
        response.read.assert_not_called()
        response.length = None
        response.read.return_value = b"x" * (LIMIT + 1)
        assert download("/a") == (b"", "too_large")
        response.read.assert_called_once_with(LIMIT + 1)
        response.read.return_value = b"{}"
        assert download("/a") == (b"{}", None)


def test_municipal_names() -> None:
    gpd = pytest.importorskip("geopandas")
    frame = gpd.GeoDataFrame(
        {"公園名": ["黒磯公園"]}, geometry=gpd.points_from_xy([140], [37]), crs=4326
    )
    assert confirmed_parks(frame)
    frame["公園名"] = ["公園駐車場"]
    assert not confirmed_parks(frame)
    assert not confirmed_parks(frame.drop(columns=["公園名"]))

    for column in ("名称", "Name"):
        renamed = frame.rename(columns={"公園名": column})
        renamed[column] = [" 烏ヶ森公園 "]
        assert confirmed_parks(renamed)
        renamed[column] = [None]
        assert not confirmed_parks(renamed)


def test_park_review_from_geojson_bytes() -> None:
    from unittest.mock import Mock

    from .__main__ import inspect_content, scenarios

    pytest.importorskip("geopandas")
    pytest.importorskip("pyogrio")
    uri = f"https://{HOST}/ckan/dataset/a/resource/9acb8fe5-0665-4146-ba77-847d02cd9e4e/download/c.geojson"
    body = """{"type":"FeatureCollection","features":[
        {"type":"Feature","properties":{"Name":"烏ヶ森公園"},
         "geometry":{"type":"Point","coordinates":[139.96,36.89]}}
    ]}""".encode()
    runtime = distributions.VectorRuntime(uri, body)
    resource = Mock()
    resource.provenance.resource_identifier = "unknown"
    frame = runtime.read_dataframe(uri)
    resource.open.return_value = frame
    case = scenarios()[0]
    result = inspect_content(resource, {}, case, runtime)
    assert result["review"] is True
    assert result["review_reason"] == "municipal_park_names"
    frame.loc[0, "Name"] = "烏ヶ森公園駐車場"
    assert inspect_content(resource, {}, case, runtime)["review"] is None
    frame.loc[0, "Name"] = "烏ヶ森公園"
    frame.geometry = frame.geometry.translate(xoff=1)
    assert inspect_content(resource, {}, case, runtime)["review"] is False
    with pytest.raises(ValueError):
        runtime.read_dataframe(uri + ".zip")


@pytest.mark.parametrize("bucket", sorted(distributions.STORAGE_HOSTS))
def test_only_follow_the_matching_storage_object_once(bucket: str) -> None:
    from unittest.mock import Mock, call

    key = "9acb8fe5-0665-4146-ba77-847d02cd9e4e"
    path = f"/ckan/dataset/catalog/resource/{key}/download/01.geojson"
    target = f"/ckan/resources/{key}/01.geojson?signature=example"
    url = f"https://{bucket}{target}"
    other = next(iter(distributions.STORAGE_HOSTS - {bucket}))
    assert distributions.storage_path(path, url, other) is None
    for invalid in (
        url.replace("https:", "http:"),
        url.replace(".com/", ".com.example/"),
        url.replace("01.geojson", "02.geojson"),
        url.replace(key, "other"),
        url + "#fragment",
        url.replace("01.geojson", "../01.geojson"),
    ):
        assert distributions.storage_path(path, invalid, bucket) is None

    with (
        patch.object(distributions, "HTTPSConnection") as connect,
        patch.object(distributions, "sleep"),
    ):
        catalog, storage = Mock(), Mock()
        connect.side_effect = [catalog, storage]
        redirect = catalog.getresponse.return_value
        redirect.status = 302
        redirect.getheader.return_value = url
        result = storage.getresponse.return_value
        result.status, result.length = 200, 2
        result.read.return_value = b"{}"
        assert download(path, storage_hosts=frozenset({bucket})) == (b"{}", None)
        assert connect.call_args_list == [
            call(HOST, timeout=30),
            call(bucket, timeout=30),
        ]
        assert storage.request.call_args.args == ("GET", target)
        result.read.assert_called_once_with(LIMIT + 1)
        for status, expected in [(302, "redirect"), (200, "too_large")]:
            connect.side_effect = [catalog, storage]
            result.status, result.length = status, LIMIT + 1
            assert download(path, storage_hosts=frozenset({bucket})) == (b"", expected)
        connect.side_effect = [catalog]
        assert download(path) == (b"", "redirect")


def test_mixed_park_features_stay_unjudged() -> None:
    from unittest.mock import Mock

    from .__main__ import inspect_content, scenarios

    gpd = pytest.importorskip("geopandas")
    frame = gpd.GeoDataFrame(
        {
            "名称": [
                "那珂川河畔運動公園",
                "那珂川河畔公園プール",
                "にしなすの運動公園",
                "塩原運動公園",
                "関谷南公園",
            ]
        },
        geometry=gpd.points_from_xy([139.95] * 5, [36.95] * 5),
        crs=4326,
    )
    resource = Mock()
    resource.open.return_value = frame
    item = inspect_content(resource, {}, scenarios()[0], runtime=Mock())
    assert item["review"] is None
    assert item["review_reason"] == "partial_park_names"
    assert item["park_name_matches"] == 4
    report = audit(
        [
            {
                "case": {"id": "park"},
                "provider": "p",
                "results": [dict(item, read="ok", rank=1)],
            }
        ]
    )
    assert report["manual_review"][0]["park_name_matches"] == 4


@pytest.mark.parametrize("bucket", sorted(distributions.STORAGE_HOSTS))
def test_evaluation_rejects_oversized_and_direct_storage_before_download(
    bucket: str,
) -> None:
    from unittest.mock import Mock

    import rhinestone as rs

    from .__main__ import evaluate, queries, scenarios

    case = scenarios()[0]
    query = queries(case)[0]
    large, direct = Mock(), Mock()
    large.uri = f"https://{HOST}/ckan/dataset/a/resource/9acb8fe5-0665-4146-ba77-847d02cd9e4e/download/c.geojson"
    large.format = "geojson"
    large.metadata.raw = {"license_id": "cc-by"}
    large.provenance.raw = {"resource": {"size": LIMIT + 1}}
    direct.uri = f"https://{bucket}/ckan/resources/b/c.geojson"
    results = rs.SearchResults({"p": (large, direct)})
    with (
        patch.object(rs, "search", return_value=results),
        patch.object(distributions, "HTTPSConnection") as connect,
    ):
        run = evaluate(case, query, [HOST, bucket])
    connect.assert_not_called()
    direct.open.assert_not_called()
    assert [r["skip_reason"] for r in run["results"]] == ["too_large", "redirect_only"]


@pytest.mark.parametrize(
    "fmt,ext", [("shapefile", "zip"), ("kml", "kml"), ("gpkg", "gpkg")]
)
def test_direct_vector_scope(fmt: str, ext: str) -> None:
    url = urlsplit(
        f"https://{HOST}/ckan/dataset/x/resource/9acb8fe5-0665-4146-ba77-847d02cd9e4e/download/data.{ext}"
    )
    assert exclusion(url, fmt, {}) is None
    assert exclusion(url, "geojson", {}) == "format_mismatch"
    assert exclusion(url, fmt, {"private": True}) == "access_restricted"


def test_feature_probe() -> None:
    body = b'{"type":"Feature","properties":{"value":3},"geometry":{"type":"Point","coordinates":[140,36]}}'
    uri = "https://example.org/a.geojson"
    assert distributions.prepare_vector(uri, body) == (body, None)
    with pytest.raises(ValueError):
        distributions.prepare_vector(uri, b'{"type":"Point"}')
    pytest.importorskip("geopandas")
    pytest.importorskip("pyogrio")
    frame = distributions.VectorRuntime(uri, body).read_dataframe(uri)
    assert frame["value"].tolist() == [3]
    assert frame.geometry.x.tolist() == [140]


def test_archive_selection_and_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import BytesIO
    from zipfile import ZipFile

    def archive(*names: str) -> bytes:
        stream = BytesIO()
        with ZipFile(stream, "w") as zip_file:
            for name in names:
                zip_file.writestr(name, b"part")
        return stream.getvalue()

    parts = ("nested/a.SHP", "nested/a.shx", "nested/a.dbf")
    prepare = distributions.single_shapefile
    body, reason = prepare(archive(*parts, "../extra.txt", "other.dbf"))
    assert reason is None
    with ZipFile(BytesIO(body)) as cleaned:
        assert set(cleaned.namelist()) == {"data.shp", "data.shx", "data.dbf"}
    assert prepare(archive(*parts, "b.shp"))[1] == "ambiguous_shapefile"
    assert prepare(archive(*parts, "nested/a.DBF"))[1] == "ambiguous_shapefile"
    assert prepare(archive("a.shp", "a.shx", "b.dbf"))[1] == "incomplete_shapefile"
    monkeypatch.setattr(distributions, "ARCHIVE_LIMIT", 11)
    assert prepare(archive(*parts))[1] == "archive_limit"


def test_reject_unexpected_vector_content() -> None:
    prepare = distributions.prepare_vector
    assert prepare("a.kml", b"<!DOCTYPE kml><kml/>")[1] == "external_xml"
    assert prepare("a.kml", b"<kml><NetworkLink/></kml>")[1] == "unsupported_kml"
    with pytest.raises(ValueError):
        prepare("a.gpkg", b"SQLite format 3\x00")
    runtime = distributions.VectorRuntime("https://example.org/a.zip", b"")
    with pytest.raises(ValueError):
        runtime.read_dataframe("/vsizip//vsicurl/https://example.org/b.zip")


def test_native_vector_probes(tmp_path: Path) -> None:
    from importlib import import_module
    from io import BytesIO
    from zipfile import ZipFile

    pytest.importorskip("geopandas")
    pytest.importorskip("pyogrio")
    gpd = import_module("geopandas")
    frame = gpd.GeoDataFrame(
        {"name": ["park"]}, geometry=gpd.points_from_xy([140], [36]), crs=4326
    )
    frame.to_file(tmp_path / "park.shp")
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for file in tmp_path.iterdir():
            archive.write(file, "sub/" + file.name)
    path = tmp_path / "park.gpkg"
    frame.to_file(path, layer="parks")
    kml = b'<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><Point><coordinates>140,36</coordinates></Point></Placemark></Document></kml>'
    for name, body in [
        ("park.zip", stream.getvalue()),
        ("park.gpkg", path.read_bytes()),
        ("park.kml", kml),
    ]:
        uri = "https://example.org/" + name
        data, reason = distributions.prepare_vector(name, body)
        assert reason is None
        runtime = distributions.VectorRuntime(uri, data)
        target = "/vsizip//vsicurl/" + uri if name.endswith(".zip") else uri
        assert runtime.read_dataframe(target).geometry.x.tolist() == [140]
    frame.to_file(path, layer="other")
    assert (
        distributions.prepare_vector(path.name, path.read_bytes())[1]
        == "ambiguous_layer"
    )
