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
STORAGE = "gsic-opendata.s3.amazonaws.com"
LIMIT = 8 * 1024 * 1024
DIRECT = re.compile(
    r"/ckan/dataset/([A-Za-z0-9_-]+)/resource/([a-f0-9-]{36})/download/([A-Za-z0-9_-]+[.]geojson)"
)
# Mirrors can omit the original restriction field. Track both CKAN URL forms.
REVIEW_DATASETS = {
    "05eb60fa-6f9c-4f37-8235-9b3cb5ca7513": "ksj-p27-13",
    "4ed13475-3836-4f80-b4ad-b5b1e426bee3": "ksj-p20-14",
    "6ab94455-aa13-4c48-93d3-ee37eb732b38": "ksj-p35-20",
    "85447c9a-fc7a-4b7d-9189-0428dd883adb": "ksj-w01-15",
    "bd4276c3-82de-492f-a17a-bc6d9515f26b": "ksj-p31-01",
    "ddcf5d91-faa2-42d8-b937-80a9aaca124d": "ksj-p02-13",
    "fa2be2f5-f5ca-44ed-9426-af9cc5dca602": "ksj-p13-09",
}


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
    match = DIRECT.fullmatch(url.path)
    if not match:
        return "not_direct"
    if package.get("private") or package.get("charge") not in (None, "", "無償"):
        return "access_restricted"
    if (
        match[1] in REVIEW_DATASETS
        or match[1] in REVIEW_DATASETS.values()
        or any(
            str(package.get(key) or "").strip()
            for key in ("restriction", "license_agreement")
        )
    ):
        return "terms_review"
    return None


class DownloadError(OSError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"HTTP {status}")


def storage_path(path: str, location: str) -> str | None:
    """Accept only the same CKAN resource and plain file in the observed bucket."""
    match = DIRECT.fullmatch(path)
    if not match or not location.startswith(f"https://{STORAGE}/"):
        return None
    target = urlsplit(location)
    if target.fragment or target.path != f"/ckan/resources/{match[2]}/{match[3]}":
        return None
    return target.path + ("?" + target.query if target.query else "")


def download(path: str, *, allow_storage: bool = False) -> tuple[bytes, str | None]:
    return _get(HOST, quote(path, safe="/%:@!$&'()*+,;=-._~"), allow_storage)


def _get(host: str, path: str, allow_storage: bool) -> tuple[bytes, str | None]:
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
            if allow_storage and response.status == 302:
                target = storage_path(path, response.getheader("Location", ""))
                if target:
                    # Never record the signed URL or follow a second redirect.
                    return _get(STORAGE, target, False)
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
