"""Bounded, serial downloads for the G-Spatial Information Center probe."""

import json
import re
from collections.abc import Mapping
from http.client import HTTPSConnection
from importlib import import_module
from io import BytesIO
from shutil import copyfileobj
from time import sleep
from typing import Any
from urllib.parse import SplitResult, quote, urlsplit
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HOST = "www.geospatial.jp"
STORAGE_HOSTS = frozenset(
    {"gsic-opendata.s3.amazonaws.com", "ckan-storage.s3.amazonaws.com"}
)
EVACUATION_ID = "db74071f-cd0a-406d-ba3d-57c7a25d9925"
LIMIT = 48 * 1024 * 1024
ARCHIVE_LIMIT = 256 * 1024 * 1024
DIRECT = re.compile(
    r"/ckan/dataset/[A-Za-z0-9_-]+/resource/([a-f0-9-]{36})/download/([A-Za-z0-9_-]+[.](?:geojson|zip|kml|gpkg))"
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
    extensions = {
        "geojson": ".geojson",
        "shapefile": ".zip",
        "gpkg": ".gpkg",
        "kml": ".kml",
    }
    if not fmt or fmt not in extensions or not url.path.endswith(extensions[fmt]):
        return "format_mismatch"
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


def single_shapefile(body: bytes) -> tuple[bytes, str | None]:
    """Isolate one matching set of components without extracting remote paths."""
    with ZipFile(BytesIO(body)) as archive:
        files = archive.infolist()
        if len(files) > 128 or sum(f.file_size for f in files) > ARCHIVE_LIMIT:
            return b"", "archive_limit"
        shapes = [f.filename for f in files if f.filename.lower().endswith(".shp")]
        if len(shapes) != 1:
            return b"", "ambiguous_shapefile"
        stem = shapes[0][:-4]
        parts: dict[str, ZipInfo] = {}
        for entry in files:
            base, _, ext = entry.filename.rpartition(".")
            ext = ext.lower()
            if base != stem or ext not in {"shp", "dbf", "shx", "prj", "cpg"}:
                continue
            if ext in parts:
                return b"", "ambiguous_shapefile"
            parts[ext] = entry
        if not {"shp", "dbf", "shx"} <= parts.keys():
            return b"", "incomplete_shapefile"
        buffer = BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED, compresslevel=1) as clean:
            for ext, part in parts.items():
                with (
                    archive.open(part) as source,
                    clean.open("data." + ext, "w") as target,
                ):
                    copyfileobj(source, target, length=1024 * 1024)
        return buffer.getvalue(), None


def prepare_vector(path: str, body: bytes) -> tuple[bytes, str | None]:
    if path.endswith(".zip"):
        return single_shapefile(body)
    if path.endswith(".geojson"):
        obj = json.loads(body)
        if (
            not isinstance(obj, dict)
            or "type" not in obj
            or obj["type"]
            not in (
                "Feature",
                "FeatureCollection",
            )
        ):
            raise ValueError("Expected GeoJSON Feature or FeatureCollection")
        return body, None
    if path.endswith(".kml"):
        from xml.etree import ElementTree

        xml = body.decode("utf-8-sig")
        if "<!DOCTYPE" in xml:
            return b"", "external_xml"
        root = ElementTree.fromstring(xml)
        if root.tag.split("}")[-1] != "kml" or any(
            node.tag.split("}")[-1] in {"NetworkLink", "Link", "Url"}
            for node in root.iter()
        ):
            return b"", "unsupported_kml"
    elif not (
        path.endswith(".gpkg")
        and body.startswith(b"SQLite format 3\x00")
        and body[68:72] == b"GPKG"
    ):
        raise ValueError("Expected GeoPackage")
    if len(import_module("pyogrio").list_layers(body)) != 1:
        return b"", "ambiguous_layer"
    return body, None


class VectorRuntime:
    """Only open the checked in-memory distribution, preserving adapter options."""

    def __init__(self, uri: str, body: bytes) -> None:
        self.uri = uri
        self.body = body

    def read_dataframe(self, uri: str, **options: Any) -> Any:
        if uri != self.uri and not (
            self.uri.endswith(".zip") and uri == "/vsizip//vsicurl/" + self.uri
        ):
            raise ValueError("Unexpected distribution URI")
        return import_module("pyogrio").read_dataframe(self.body, **options)
