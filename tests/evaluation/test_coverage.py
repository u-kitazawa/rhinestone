"""Offline checks for the distribution audit."""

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
                {"read": "ok", "resource": "b", "rank": 4, "review": False},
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


def test_catalog_scope() -> None:
    url = urlsplit(f"https://{HOST}/ckan/dataset/a/resource/b/download/c.geojson")
    assert exclusion(url, "geojson", "CC-BY") is None
    assert exclusion(url, "geojson", None) == "license_unconfirmed"
    assert exclusion(url, "gpkg", "CC-BY") == "not_plain_geojson"
    assert exclusion(url._replace(query="x"), "geojson", "CC-BY") == "not_direct"
    assert exclusion(url._replace(netloc="x"), "geojson", "CC-BY") == "outside_catalog"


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
