"""Bounded downstream previews; no provider-specific retrieval rules in Core."""

import base64
import http.client
import io
import ipaddress
import json
import math
import os
import re
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Mapping
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

MAX_DOWNLOAD = 32 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024
MAX_OUTPUT = 4 * 1024 * 1024
MAX_FEATURES = 500
MAX_MEMBERS = 256
MAX_REQUESTS = 128
MAX_SECONDS = 35
MAX_PIXELS = 512
PREVIEW_SLOT = threading.BoundedSemaphore(1)

VECTOR = {
    "geojson": (".geojson", ("GeoJSON",)),
    "shapefile": (".shp", ("ESRI Shapefile",)),
    "gpkg": (".gpkg", ("GPKG",)),
    "gml": (".gml", ("GML",)),
    "citygml": (".gml", ("GML",)),
    "kml": (".kml", ("KML", "LIBKML")),
    "flatgeobuf": (".fgb", ("FlatGeobuf",)),
    "gpx": (".gpx", ("GPX",)),
}
RASTER = {
    "geotiff": (".tif", "GTiff"),
    "cog": (".tif", "GTiff"),
    "netcdf": (".nc", "netCDF"),
    "jpeg2000": (".jp2", "JP2OpenJPEG"),
    "png": (".png", "PNG"),
    "jpeg": (".jpg", "JPEG"),
}
TABLE = {"csv": ".csv", "tsv": ".tsv", "json": ".json", "xlsx": ".xlsx", "xls": ".xls"}
SUFFIXES = {value[0]: key for key, value in VECTOR.items()}
SUFFIXES.update({value[0]: key for key, value in RASTER.items()})
SUFFIXES.update({value: key for key, value in TABLE.items()})
SUFFIXES.update(
    {
        ".shp": "shapefile",
        ".gml": "gml",
        ".tif": "geotiff",
        ".tiff": "geotiff",
        ".jpeg": "jpeg",
        ".citygml": "citygml",
    }
)
# Sidecars for recognized datasets only. Never extract executable files or VRT.
SIDECARS = {".dbf", ".shx", ".prj", ".cpg", ".qix", ".sbn", ".sbx"}


class PreviewError(Exception):
    """Human-readable preview limitation or failure."""


def plan_kind(plan):
    if not plan or plan.get("credential"):
        return None
    uri = plan.get("uri", "")
    if urlsplit(uri).scheme not in {"http", "https"}:
        return None
    options = plan.get("options", {})
    tile = options.get("tile")
    if (isinstance(tile, Mapping) and tile.get("scheme") == "xyz") or all(
        token in uri for token in ("{z}", "{x}", "{y}")
    ):
        return "tile"
    fmt = plan.get("format")
    if fmt == "wms":
        return "wms"
    if options.get("archive") == "zip" or fmt == "zip":
        return "archive"
    if plan.get("kind") not in {"file", "remote-dataset"}:
        return None
    if fmt in VECTOR:
        return "vector"
    if fmt in RASTER:
        return "raster"
    if fmt in TABLE:
        return "table"
    return None


def public_addr(host, port):
    """Resolve once, reject any non-public answer, then connect to numeric IP."""
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = [entry[4][0] for entry in answers]
    if not addresses or any(
        not ipaddress.ip_address(value).is_global
        or ipaddress.ip_address(value).is_multicast
        for value in addresses
    ):
        raise PreviewError("公開インターネットの配布先のみ取得できます。")
    return addresses[0]


class Transport:
    def __init__(self):
        self.left = MAX_DOWNLOAD
        self.requests = 0
        self.deadline = time.monotonic() + MAX_SECONDS

    def get(self, url, byte_range=None):
        for _ in range(4):
            self.requests += 1
            remaining = self.deadline - time.monotonic()
            if remaining <= 0 or self.requests > MAX_REQUESTS:
                raise PreviewError("取得時間または通信回数の上限です。")
            parts = urlsplit(url)
            if (
                parts.scheme not in {"http", "https"}
                or not parts.hostname
                or parts.username is not None
                or parts.password is not None
                or parts.fragment
                or any(ord(char) < 32 for char in url)
            ):
                raise PreviewError("取得できない配布URLです。")
            port = parts.port or (443 if parts.scheme == "https" else 80)
            if port != (443 if parts.scheme == "https" else 80):
                raise PreviewError("HTTP/HTTPSの標準ポートのみ取得できます。")
            host = parts.hostname
            address = public_addr(host, port)
            cls = (
                http.client.HTTPSConnection
                if parts.scheme == "https"
                else http.client.HTTPConnection
            )
            kwargs = (
                {"context": ssl.create_default_context()}
                if parts.scheme == "https"
                else {}
            )
            conn = cls(host, port, timeout=min(10, remaining), **kwargs)
            # Keep original Host/TLS SNI and certificate validation; prevent DNS rebinding.
            conn._create_connection = (
                lambda _addr, timeout, source_address: socket.create_connection(
                    (address, port), timeout, source_address
                )
            )
            try:
                path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
                headers = {
                    "User-Agent": "rhinestone-playground",
                    "Accept-Encoding": "identity",
                }
                if byte_range:
                    headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
                conn.request("GET", path, headers=headers)
                response = conn.getresponse()
                if response.status in {301, 302, 303, 307, 308}:
                    destination = response.getheader("Location")
                    if not destination:
                        raise PreviewError("配布先のリダイレクトが不正です。")
                    url = urljoin(url, destination)
                    continue
                if response.status not in {200, 206}:
                    raise PreviewError(f"配布元がHTTP {response.status}を返しました。")
                if (
                    response.getheader("Content-Encoding", "identity").lower()
                    != "identity"
                ):
                    raise PreviewError("圧縮HTTP応答はプレビュー対象外です。")
                length = response.getheader("Content-Length")
                if length and int(length) > self.left:
                    raise PreviewError("取得容量32MiBの上限を超えています。")
                result = bytearray()
                while True:
                    if time.monotonic() >= self.deadline:
                        raise PreviewError("取得時間の上限です。")
                    chunk = response.read1(min(65536, self.left + 1))
                    if not chunk:
                        break
                    self.left -= len(chunk)
                    if self.left < 0:
                        raise PreviewError("取得容量32MiBの上限を超えています。")
                    result.extend(chunk)
                return (
                    response.status,
                    response.getheader("Content-Range"),
                    bytes(result),
                )
            finally:
                conn.close()
        raise PreviewError("リダイレクト回数の上限です。")

    def download(self, url):
        status, _, data = self.get(url)
        if status != 200:
            raise PreviewError("完全なデータ応答を取得できませんでした。")
        return data


class RangeFile(io.RawIOBase):
    """Read a TIFF through bounded, validated HTTP ranges, never through GDAL URLs."""

    chunk_size = 256 * 1024

    def __init__(self, transport, url):
        self.transport, self.url = transport, url
        self.pos = 0
        self.cache = {}
        status, header, data = transport.get(url, (0, self.chunk_size - 1))
        if status == 200:
            self.full = data
            self.size = len(data)
        else:
            self.full = None
            match = self._range(header, data, 0, self.chunk_size - 1)
            self.size = int(match[3])
            self.cache[0] = data

    @staticmethod
    def _range(header, data, start, end):
        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", header or "")
        if (
            not match
            or int(match[1]) != start
            or int(match[2]) != min(end, int(match[3]) - 1)
            or len(data) != int(match[2]) - start + 1
        ):
            raise PreviewError("Range応答が不正です。")
        return match

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        position = {
            0: lambda: offset,
            1: lambda: self.pos + offset,
            2: lambda: self.size + offset,
        }[whence]()
        if position < 0:
            raise ValueError("negative seek")
        self.pos = position
        return position

    def read(self, size=-1):
        end = self.size if size < 0 else min(self.size, self.pos + size)
        if end - self.pos > MAX_DOWNLOAD:
            raise PreviewError("単一読み込みの容量上限です。")
        if self.full is not None:
            result = self.full[self.pos : end]
            self.pos += len(result)
            return result
        result = bytearray()
        while self.pos < end:
            start = self.pos // self.chunk_size * self.chunk_size
            if start not in self.cache:
                requested_end = min(self.size - 1, start + self.chunk_size - 1)
                status, header, data = self.transport.get(
                    self.url, (start, requested_end)
                )
                if (
                    status != 206
                    or int(self._range(header, data, start, requested_end)[3])
                    != self.size
                ):
                    raise PreviewError("配布元のRange応答が変化しました。")
                self.cache[start] = data
            part = self.cache[start][
                self.pos - start : min(end - start, self.chunk_size)
            ]
            if not part:
                raise PreviewError("Range応答の読み込みに失敗しました。")
            result.extend(part)
            self.pos += len(part)
        return bytes(result)

    def readinto(self, buffer):
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)


class RangeBroker:
    """Parser-side IPC client: only the selected URI's byte ranges are permitted."""

    def __init__(self, connection, url):
        self.connection = connection
        self.url = url

    def get(self, url, byte_range):
        if url != self.url or byte_range is None:
            raise PreviewError("選択したTIFF以外は取得できません。")
        try:
            self.connection.send_bytes(json.dumps(byte_range).encode())
            response = json.loads(self.connection.recv_bytes(4096))
            if "error" in response:
                raise PreviewError(response["error"])
            data = self.connection.recv_bytes(MAX_DOWNLOAD)
        except (EOFError, OSError, ValueError) as error:
            raise PreviewError("Range取得プロセスとの通信に失敗しました。") from error
        return response["status"], response["header"], data


def serve_ranges(connection, transport, url):
    """Network-only process; accepts offsets, never URLs or arbitrary commands."""
    while True:
        try:
            request = json.loads(connection.recv_bytes(256))
        except EOFError:
            return
        except (OSError, ValueError):
            return
        if (
            not isinstance(request, list)
            or len(request) != 2
            or any(type(value) is not int for value in request)
            or not 0 <= request[0] <= request[1] < 2**63
            or request[1] - request[0] + 1 > RangeFile.chunk_size
        ):
            connection.send_bytes(b'{"error":"Invalid range"}')
            return
        try:
            status, header, data = transport.get(url, tuple(request))
            connection.send_bytes(
                json.dumps({"status": status, "header": header}).encode()
            )
            connection.send_bytes(data)
        except PreviewError as error:
            connection.send_bytes(json.dumps({"error": str(error)}).encode())
        except (OSError, ValueError):
            connection.send_bytes(b'{"error":"Range request failed"}')
            return


@contextmanager
def range_transport(transport, url, *, isolate):
    # Production Linux: fork network-only broker before applying seccomp in parser.
    # The only connection inherited by the parser is narrow, messages are JSON,
    # and the broker pins the selected URI and retains the original byte/time budget.
    if not isolate or not sys.platform.startswith("linux"):
        yield transport
        return
    from multiprocessing import Pipe

    parser, broker = Pipe(duplex=True)
    try:
        pid = os.fork()
    except OSError:
        parser.close()
        broker.close()
        raise
    if pid == 0:
        parser.close()
        try:
            # Do not keep the outer process's stdio pipes alive on timeout.
            for fd in (0, 1, 2):
                try:
                    os.close(fd)
                except OSError:
                    pass
            serve_ranges(broker, transport, url)
        finally:
            broker.close()
            os._exit(0)
    broker.close()
    try:
        block_native_network()
        yield RangeBroker(parser, url)
    finally:
        parser.close()
        # Reap even if GDAL aborted while a network request was in flight.
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)


def member_name(info):
    """Return a ZIP member name, recovering names stored without the UTF-8 flag."""
    if info.flag_bits & 0x800:
        return info.filename
    # zipfile decodes these as CP437. Japanese archives hold CP932 (or UTF-8), and
    # CP932 characters such as 表 end in the byte for a backslash.
    raw = info.orig_filename.split("\0")[0].encode("cp437")
    for encoding in ("utf-8", "cp932"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    return info.filename


def unpack_zip(data, root):
    paths = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if (
            len(entries) > MAX_MEMBERS
            or sum(info.file_size for info in entries) > MAX_EXPANDED
        ):
            raise PreviewError("ZIPの展開容量64MiBまたは256項目の上限です。")
        seen = set()
        for info in entries:
            name = member_name(info)
            path = PurePosixPath(name)
            mode = (info.external_attr >> 16) & 0o170000
            if (
                not path.parts
                or path.is_absolute()
                or ".." in path.parts
                or "\\" in name
                or ":" in name
                or mode not in {0, stat.S_IFREG, stat.S_IFDIR}
                or path in seen
            ):
                raise PreviewError("安全でないZIP内パスまたは特殊ファイルです。")
            seen.add(path)
            suffix = path.suffix.lower()
            if info.is_dir() or suffix not in SUFFIXES.keys() | SIDECARS:
                continue
            if info.flag_bits & 1:
                raise PreviewError("暗号化ZIPには対応していません。")
            target = root.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target.open("xb") as dest:
                remaining = info.file_size
                while chunk := source.read(min(65536, remaining + 1)):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise PreviewError("ZIPの展開サイズが不正です。")
                    dest.write(chunk)
            if suffix in SUFFIXES:
                paths.append((target, SUFFIXES[suffix]))
    return paths


def vector_preview(path, fmt, encoding=None):
    import fiona
    from defusedxml.ElementTree import parse
    from fiona.transform import transform_geom
    from shapely.geometry import mapping, shape

    if fmt in {"gml", "citygml", "kml", "gpx"}:
        # Reject DTD/entities before GDAL sees XML. No provider-provided open options.
        parse(path, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    drivers = VECTOR[fmt][1]
    layers = fiona.listlayers(path, enabled_drivers=list(drivers))
    features, rows, bounds, details = [], [], [], []
    remaining = MAX_FEATURES
    output_size = 0
    for layer in layers[:5]:
        with fiona.open(
            path,
            layer=layer,
            enabled_drivers=list(drivers),
            encoding=encoding,
            allow_unsupported_drivers=True,
        ) as dataset:
            if dataset.driver not in drivers:
                raise PreviewError("宣言形式と実ファイル形式が一致しません。")
            details.append(layer)
            for feature in dataset:
                if remaining <= 0:
                    break
                remaining -= 1
                properties = dict(feature.properties)
                if len(rows) < 20:
                    rows.append(
                        {k: str(v)[:200] for k, v in list(properties.items())[:15]}
                    )
                if feature.geometry is None or not dataset.crs:
                    continue
                geom = shape(transform_geom(dataset.crs, "EPSG:4326", feature.geometry))
                if geom.is_empty:
                    continue
                # Limit output at the geometry level, not just the number of rows.
                geom = geom.simplify(0.0001, preserve_topology=True)
                item = {"type": "Feature", "geometry": mapping(geom), "properties": {}}
                item_size = len(json.dumps(item))
                if item_size > 128 * 1024:
                    continue
                features.append(item)
                bounds.append(geom.bounds)
                output_size += item_size
                if output_size > MAX_OUTPUT // 3:
                    features.pop()
                    bounds.pop()
                    remaining = 0
                    break
    center = (
        [
            (min(b[0] for b in bounds) + max(b[2] for b in bounds)) / 2,
            (min(b[1] for b in bounds) + max(b[3] for b in bounds)) / 2,
        ]
        if bounds
        else None
    )
    return {
        "kind": "vector",
        "features": features,
        "center": center,
        "rows": rows,
        "layers": details,
        "note": f"先頭最大{MAX_FEATURES}地物・5レイヤー、EPSG:4326への変換・簡略化あり",
    }


def image_result(data, note):
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > 4_000_000 or image.format not in {
            "PNG",
            "JPEG",
            "WEBP",
        }:
            raise PreviewError("画像の寸法または形式がプレビュー上限外です。")
        image.thumbnail((MAX_PIXELS, MAX_PIXELS))
        out = io.BytesIO()
        image.convert("RGB").save(out, format="PNG")
    return {
        "kind": "image",
        "image": base64.b64encode(out.getvalue()).decode(),
        "note": note,
    }


def raster_preview(path, fmt, opener=None):
    import numpy as np
    import rasterio
    from PIL import Image
    from rasterio.enums import Resampling
    from rasterio.windows import from_bounds

    with rasterio.Env(
        GDAL_CACHEMAX=32 * 1024 * 1024,
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_PAM_ENABLED="NO",
        PROJ_NETWORK="OFF",
    ):
        with rasterio.open(path, driver=RASTER[fmt][1], opener=opener) as dataset:
            if dataset.tags(ns="OVERVIEWS").get("OVERVIEW_FILE"):
                raise PreviewError("外部overviewを参照するラスターは対象外です。")
            if dataset.count < 1 or dataset.driver != RASTER[fmt][1]:
                raise PreviewError("プレビュー可能なラスターバンドがありません。")
            if any(
                h * w * np.dtype(dataset.dtypes[0]).itemsize > 32 * 1024 * 1024
                for h, w in dataset.block_shapes
            ):
                raise PreviewError("ラスターブロックの展開容量上限です。")
            window = None
            if dataset.crs and dataset.crs.to_epsg() == 4326:
                # For global datasets, prioritize Japan without inventing a CRS.
                west, south = (
                    max(122, dataset.bounds.left),
                    max(20, dataset.bounds.bottom),
                )
                east, north = (
                    min(154, dataset.bounds.right),
                    min(46, dataset.bounds.top),
                )
                if west < east and south < north:
                    window = from_bounds(west, south, east, north, dataset.transform)
            values = dataset.read(
                1,
                window=window,
                out_shape=(256, 256),
                masked=True,
                resampling=Resampling.nearest,
            ).astype("float64")
            valid = np.isfinite(values.filled(np.nan)) & ~np.ma.getmaskarray(values)
            if not valid.any():
                raise PreviewError("有効なラスターピクセルがありません。")
            minimum, maximum = (
                float(values.data[valid].min()),
                float(values.data[valid].max()),
            )
            pixels = np.zeros(values.shape, dtype=np.uint8)
            if maximum > minimum:
                pixels[valid] = (
                    (values.data[valid] - minimum) / (maximum - minimum) * 255
                ).astype(np.uint8)
            out = io.BytesIO()
            Image.fromarray(pixels).save(out, format="PNG")
            return {
                "kind": "image",
                "image": base64.b64encode(out.getvalue()).decode(),
                "note": f"バンド1・256×256縮小、値域 {minimum:.4g}–{maximum:.4g}、元サイズ {dataset.width}×{dataset.height}、CRS {dataset.crs}（黒は欠損を含む）",
            }


def table_preview(path, fmt, encoding=None):
    import pandas as pd

    if fmt in {"csv", "tsv"}:
        try:
            frame = pd.read_csv(
                path,
                nrows=100,
                encoding=encoding or "utf-8-sig",
                sep="\t" if fmt == "tsv" else ",",
            )
        except UnicodeDecodeError:
            if encoding:
                raise
            frame = pd.read_csv(
                path, nrows=100, encoding="cp932", sep="\t" if fmt == "tsv" else ","
            )
    elif fmt in {"xlsx", "xls"}:
        if fmt == "xlsx":
            with zipfile.ZipFile(path) as workbook:
                entries = workbook.infolist()
                if (
                    len(entries) > MAX_MEMBERS
                    or sum(info.file_size for info in entries) > MAX_EXPANDED
                ):
                    raise PreviewError("Excelの展開容量または項目数の上限です。")
        frame = pd.read_excel(path, nrows=100, sheet_name=0)
    else:
        value = json.loads(path.read_bytes())
        if isinstance(value, list):
            frame = pd.json_normalize(value[:100])
        elif isinstance(value, dict):
            frame = pd.json_normalize([value])
        else:
            raise PreviewError("表形式のJSONではありません。")
    rows = [
        {str(k)[:100]: str(v)[:300] for k, v in row.items()}
        for row in frame.iloc[:100, :30].to_dict("records")
    ]
    return {
        "kind": "table",
        "rows": rows,
        "note": "先頭最大100行・30列（Excelは最初のシート）",
    }


def tile_preview(transport, plan, longitude, latitude, zoom):
    tile = plan.get("options", {}).get("tile", {})
    template = tile.get("url", plan["uri"])
    if template != plan["uri"] or not all(
        token in template for token in ("{z}", "{x}", "{y}")
    ):
        raise PreviewError("明示されたXYZテンプレートが必要です。")
    zoom = max(int(tile.get("min_zoom", 0)), min(zoom, int(tile.get("max_zoom", 22))))
    if not 0 <= zoom <= 22:
        raise PreviewError("タイルズーム範囲が不正です。")
    size = 2**zoom
    longitude = max(-180, min(179.999999, longitude))
    latitude = max(-85.051128, min(85.051128, latitude))
    x = int((longitude + 180) / 360 * size)
    y = int((1 - math.asinh(math.tan(math.radians(latitude))) / math.pi) / 2 * size)
    uri = (
        template.replace("{z}", str(zoom)).replace("{x}", str(x)).replace("{y}", str(y))
    )
    data = transport.download(uri)
    fmt = plan.get("format", "")
    if fmt in {"mvt", "pbf"} or urlsplit(uri).path.lower().endswith((".mvt", ".pbf")):
        import mapbox_vector_tile
        from shapely.geometry import mapping, shape

        decoded = mapbox_vector_tile.decode(
            data, default_options={"y_coord_down": True}
        )
        features, layers = [], []

        def coordinates(value, extent):
            if isinstance(value[0], int | float):
                px, py = x + value[0] / extent, y + value[1] / extent
                return [
                    px / size * 360 - 180,
                    math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * py / size)))),
                ]
            return [coordinates(item, extent) for item in value if item]

        output_size = 0
        for name, layer in list(decoded.items())[:20]:
            layers.append(name)
            for feature in layer["features"][: MAX_FEATURES - len(features)]:
                geometry = feature["geometry"]
                if not geometry.get("coordinates"):
                    continue
                geom = shape(
                    {
                        "type": geometry["type"],
                        "coordinates": coordinates(
                            geometry["coordinates"], layer["extent"]
                        ),
                    }
                )
                item = {"type": "Feature", "geometry": mapping(geom), "properties": {}}
                item_size = len(json.dumps(item))
                if item_size < 128 * 1024 and output_size + item_size < MAX_OUTPUT // 2:
                    features.append(item)
                    output_size += item_size
        return {
            "kind": "vector",
            "features": features,
            "center": [longitude, latitude],
            "layers": layers,
            "rows": [],
            "note": f"MVTタイル z={zoom}, x={x}, y={y}・最大500地物",
        }
    return image_result(
        data, f"XYZタイル z={zoom}, x={x}, y={y}・{tile.get('attribution', '')}"
    )


def wms_preview(transport, plan, layer):
    from defusedxml.ElementTree import fromstring

    uri = urlsplit(plan["uri"])
    query = dict(parse_qsl(uri.query, keep_blank_values=True))
    old = {key.lower(): value for key, value in query.items()}
    layer = layer.strip() or old.get("layers", "")
    reserved = {
        "service",
        "request",
        "version",
        "layers",
        "styles",
        "srs",
        "crs",
        "bbox",
        "width",
        "height",
        "format",
        "transparent",
    }
    query = {key: value for key, value in query.items() if key.lower() not in reserved}
    query.update(SERVICE="WMS", VERSION="1.1.1")
    if not layer:
        query["REQUEST"] = "GetCapabilities"
        data = transport.download(urlunsplit(uri._replace(query=urlencode(query))))
        root = fromstring(data, forbid_dtd=True)
        names = [
            child.text
            for element in root.iter()
            if element.tag.rsplit("}", 1)[-1] == "Layer"
            for child in element
            if child.tag.rsplit("}", 1)[-1] == "Name" and child.text
        ]
        return {
            "kind": "table",
            "rows": [{"レイヤー名": name} for name in names[:100]],
            "note": "レイヤー名を確認し、入力して再度プレビューしてください。",
        }
    query.update(
        REQUEST="GetMap",
        LAYERS=layer,
        STYLES="",
        SRS="EPSG:4326",
        BBOX="122,20,154,46",
        WIDTH="512",
        HEIGHT="416",
        FORMAT="image/png",
    )
    return image_result(
        transport.download(urlunsplit(uri._replace(query=urlencode(query)))),
        "WMS GetMap・日本周辺 EPSG:4326",
    )


def parse_file(path, fmt, encoding):
    if fmt in VECTOR:
        return vector_preview(path, fmt, encoding)
    if fmt in RASTER:
        return raster_preview(path, fmt)
    return table_preview(path, fmt, encoding)


def block_native_network():
    """Linux child: deny network and program launch during local file parsing."""
    if not sys.platform.startswith("linux"):
        return
    import ctypes
    import errno

    try:
        lib = ctypes.CDLL("libseccomp.so.2")
        lib.seccomp_init.argtypes = [ctypes.c_uint32]
        lib.seccomp_init.restype = ctypes.c_void_p
        lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
        lib.seccomp_syscall_resolve_name.restype = ctypes.c_int
        lib.seccomp_rule_add.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        lib.seccomp_rule_add.restype = ctypes.c_int
        lib.seccomp_load.argtypes = [ctypes.c_void_p]
        lib.seccomp_load.restype = ctypes.c_int
        lib.seccomp_release.argtypes = [ctypes.c_void_p]
        context = lib.seccomp_init(0x7FFF0000)
        if not context:
            raise OSError("seccomp_init")
        try:
            for name in (b"socket", b"connect", b"execve", b"execveat"):
                syscall = lib.seccomp_syscall_resolve_name(name)
                if syscall < 0 or lib.seccomp_rule_add(
                    context, 0x00050000 | errno.EPERM, syscall, 0
                ):
                    raise OSError("seccomp_rule_add")
            if lib.seccomp_load(context):
                raise OSError("seccomp_load")
        finally:
            lib.seccomp_release(context)
    except (OSError, AttributeError) as error:
        raise PreviewError(
            "ローカルファイル処理のネットワーク制限を有効化できませんでした。"
        ) from error


def generate(
    plan, longitude=139.75, latitude=35.68, zoom=8, layer="", *, isolate=False
):
    kind = plan_kind(plan)
    if not kind:
        raise PreviewError("対応する公開データ形式・AccessPlanがありません。")
    transport = Transport()
    options = plan.get("options", {})
    if kind == "tile":
        return [tile_preview(transport, plan, longitude, latitude, zoom)]
    if kind == "wms":
        return [wms_preview(transport, plan, layer)]
    fmt = plan["format"]
    if kind == "raster" and fmt in {"geotiff", "cog"}:
        # GDAL receives only our range-backed file, never the remote URI or sidecars.
        with (
            range_transport(transport, plan["uri"], isolate=isolate) as ranged,
            RangeFile(ranged, plan["uri"]) as remote,
        ):

            class Opener:
                def size(self, path):
                    return remote.size if self.isfile(path) else 0

                def isfile(self, path):
                    return Path(path).name == "preview.tif"

                def isdir(self, path):
                    return False

                def ls(self, path):
                    return []

                def mtime(self, path):
                    return 0

                def open(self, path, mode="rb"):
                    if not self.isfile(path) or mode not in {"r", "rb"}:
                        raise FileNotFoundError(path)

                    class Handle(io.RawIOBase):
                        position = 0

                        def tell(self):
                            return self.position

                        def seek(self, offset, whence=0):
                            remote.seek(self.position)
                            self.position = remote.seek(offset, whence)
                            return self.position

                        def read(self, size=-1):
                            remote.seek(self.position)
                            value = remote.read(size)
                            self.position = remote.tell()
                            return value

                        def readable(self):
                            return True

                        def seekable(self):
                            return True

                    return Handle()

            return [raster_preview("preview.tif", fmt, opener=Opener())]
    data = transport.download(plan["uri"])
    if isolate:
        block_native_network()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        if kind == "archive" or zipfile.is_zipfile(io.BytesIO(data)) and fmt != "xlsx":
            files = unpack_zip(data, root)
            entry = options.get("entry_point")
            if entry:
                files = [
                    (path, f)
                    for path, f in files
                    if path.relative_to(root).as_posix() == entry
                ]
            if not files:
                raise PreviewError("ZIP内に対応形式の配布物がありません。")
            previews = []
            for path, file_fmt in files[:3]:
                try:
                    result = parse_file(path, file_fmt, options.get("encoding"))
                    result["name"] = path.relative_to(root).as_posix()
                    previews.append(result)
                except Exception:
                    previews.append(
                        {
                            "kind": "table",
                            "rows": [],
                            "name": path.relative_to(root).as_posix(),
                            "note": "プレビューの読み込みに失敗しました。",
                        }
                    )
            if len(files) > 3:
                previews.append(
                    {
                        "kind": "table",
                        "rows": [
                            {"ZIP内の対応ファイル": p.relative_to(root).as_posix()}
                            for p, _ in files
                        ],
                        "note": "先頭3ファイルのみプレビュー。",
                    }
                )
            return previews
        suffix = (
            VECTOR[fmt][0]
            if kind == "vector"
            else RASTER[fmt][0]
            if kind == "raster"
            else TABLE[fmt]
        )
        path = root / ("data" + suffix)
        path.write_bytes(data)
        return [parse_file(path, fmt, options.get("encoding"))]


def run_preview(plan, **kwargs):
    if not PREVIEW_SLOT.acquire(blocking=False):
        raise PreviewError("別のデータを処理中です。少し待って再試行してください。")
    try:
        env = {
            key: value
            for key, value in os.environ.items()
            if key
            in {"PATH", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR", "SYSTEMROOT"}
        }
        env.update(
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            GDAL_NUM_THREADS="1",
            PROJ_NETWORK="OFF",
            GDAL_PAM_ENABLED="NO",
            GML_DOWNLOAD_SCHEMA="NO",
            GML_USE_SCHEMA_IMPORT="NO",
        )
        linux = sys.platform.startswith("linux")
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve())],
            stdin=subprocess.PIPE,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            start_new_session=linux,
        )
        try:
            stdout, _ = process.communicate(
                json.dumps({"plan": plan, **kwargs}), timeout=MAX_SECONDS + 5
            )
        except subprocess.TimeoutExpired as error:
            if linux:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            process.communicate()
            raise PreviewError("プレビューの処理時間上限です。") from error
        if len(stdout.encode()) > MAX_OUTPUT or process.returncode != 0:
            raise PreviewError(
                "プレビュー処理のメモリ・出力上限、または読込エラーです。"
            )
        try:
            value = json.loads(stdout)
        except ValueError as error:
            raise PreviewError("プレビュー処理に失敗しました。") from error
        if "error" in value:
            raise PreviewError(value["error"])
        return value["previews"]
    finally:
        PREVIEW_SLOT.release()


def worker():
    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2, 1536 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (30, 31))
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_EXPANDED, MAX_EXPANDED))
    try:
        value = generate(**json.load(sys.stdin), isolate=True)
        payload = json.dumps({"previews": value}, ensure_ascii=False, allow_nan=False)
        if len(payload.encode()) > MAX_OUTPUT:
            raise PreviewError("プレビュー出力4MiBの上限です。")
        print(payload)
    except PreviewError as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
    except Exception:
        print(
            json.dumps(
                {"error": "配布データの取得または形式の読み込みに失敗しました。"},
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    worker()
