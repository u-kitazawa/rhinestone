"""Bounded, serial downloads for the G-Spatial Information Center probe."""

import json
from http.client import HTTPSConnection
from importlib import import_module
from time import sleep
from typing import Any
from urllib.parse import SplitResult, quote

HOST = "www.geospatial.jp"
LIMIT = 8 * 1024 * 1024
LICENSES = {
    "cc-by",
    "creative commons attribution",
    "creative commons attribution 4.0",
    "cc by 4.0",
    "cc-by-4.0",
    "cc-by-2.1-jp",
    "cc-zero",
    "cc0",
    "クリエイティブ・コモンズ 表示",
    "クリエイティブ・コモンズ 表示 4.0 国際",
    "https://creativecommons.org/licenses/by/4.0/",
}


def exclusion(url: SplitResult, fmt: str | None, license_id: str | None) -> str | None:
    if url.netloc != HOST or not url.path.startswith("/ckan/dataset/"):
        return "outside_catalog"
    if url.query or url.fragment or "/download/" not in url.path:
        return "not_direct"
    if fmt != "geojson" or not url.path.lower().endswith(".geojson"):
        return "not_plain_geojson"
    if not license_id or license_id.strip().lower() not in LICENSES:
        return "license_unconfirmed"
    return None


class DownloadError(OSError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"HTTP {status}")


def download(path: str) -> tuple[bytes, str | None]:
    sleep(1)
    conn = HTTPSConnection(HOST, timeout=30)
    try:
        conn.request(
            "GET",
            quote(path, safe="/%:@!$&'()*+,;=-._~"),
            headers={
                "Accept-Encoding": "identity",
                "User-Agent": "Rhinestone-evaluation/1 (+https://github.com/u-kitazawa/rhinestone)",
            },
        )
        response = conn.getresponse()
        if 300 <= response.status < 400:
            return b"", "redirect"
        if response.status != 200:
            raise DownloadError(response.status)
        if response.length is not None and response.length > LIMIT:
            return b"", "too_large"
        body = response.read(LIMIT + 1)
        if len(body) > LIMIT:
            return b"", "too_large"
        return body, None
    finally:
        conn.close()


class GeoJSONRuntime:
    """Pass only the measured response to Pyogrio, never a second remote URL."""

    def __init__(self, uri: str, body: bytes) -> None:
        self.uri = uri
        self.body = body

    def read_dataframe(self, uri: str, **options: Any) -> Any:
        if uri != self.uri or json.loads(self.body).get("type") != "FeatureCollection":
            raise ValueError("Expected a direct GeoJSON FeatureCollection")
        return import_module("pyogrio").read_dataframe(self.body, **options)
