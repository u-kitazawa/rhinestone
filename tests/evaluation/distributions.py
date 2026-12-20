"""Bounded, serial downloads for the G-Spatial Information Center probe."""

import json
import re
from collections.abc import Mapping
from http.client import HTTPSConnection
from importlib import import_module
from time import sleep
from typing import Any
from urllib.parse import SplitResult, quote, urlsplit

HOST = "www.geospatial.jp"
STORAGE_HOSTS = frozenset(
    {"gsic-opendata.s3.amazonaws.com", "ckan-storage.s3.amazonaws.com"}
)
EVACUATION_ID = "db74071f-cd0a-406d-ba3d-57c7a25d9925"
LIMIT = 8 * 1024 * 1024
DIRECT = re.compile(
    r"/ckan/dataset/[A-Za-z0-9_-]+/resource/([a-f0-9-]{36})/download/([A-Za-z0-9_-]+[.]geojson)"
)


def exclusion(
    url: SplitResult, fmt: str | None, package: Mapping[str, Any]
) -> str | None:
    if (
        url.scheme != "https"
        or url.netloc != HOST
        or not url.path.startswith("/ckan/dataset/")
    ):
        return "outside_catalog"
    if url.query or url.fragment or "/download/" not in url.path:
        return "not_direct"
    if fmt != "geojson" or not url.path.lower().endswith(".geojson"):
        return "not_plain_geojson"
    if not DIRECT.fullmatch(url.path):
        return "not_direct"
    if package.get("private") or package.get("charge") not in (None, "", "無償"):
        return "access_restricted"
    return None


class DownloadError(OSError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"HTTP {status}")


def storage_path(path: str, location: str, host: str) -> str | None:
    """Accept only the same CKAN resource and plain file in the specified bucket."""
    match = DIRECT.fullmatch(path)
    if (
        host not in STORAGE_HOSTS
        or not match
        or not location.startswith(f"https://{host}/")
    ):
        return None
    target = urlsplit(location)
    if target.fragment or target.path != f"/ckan/resources/{match[1]}/{match[2]}":
        return None
    return target.path + ("?" + target.query if target.query else "")


def download(
    path: str, *, storage_hosts: frozenset[str] = frozenset()
) -> tuple[bytes, str | None]:
    return _get(HOST, quote(path, safe="/%:@!$&'()*+,;=-._~"), storage_hosts)


def _get(
    host: str, path: str, storage_hosts: frozenset[str]
) -> tuple[bytes, str | None]:
    sleep(1)
    conn = HTTPSConnection(host, timeout=30)
    try:
        conn.request(
            "GET",
            path,
            headers={
                "Accept-Encoding": "identity",
                "User-Agent": "Rhinestone-evaluation/1 (+https://github.com/u-kitazawa/rhinestone)",
            },
        )
        response = conn.getresponse()
        if 300 <= response.status < 400:
            if response.status == 302 and storage_hosts:
                location = response.getheader("Location", "")
                for bucket in storage_hosts:
                    target = storage_path(path, location, bucket)
                    if target:
                        # Never record the signed URL or follow a second redirect.
                        return _get(bucket, target, frozenset())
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
