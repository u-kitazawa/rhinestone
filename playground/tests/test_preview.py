import io
import json
import socket
import zipfile
from unittest.mock import patch

import fiona
import numpy as np
import pytest
from PIL import Image
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from playground import preview


def plan(fmt, uri="https://example.test/data", **options):
    return {"uri": uri, "kind": "file", "format": fmt, "options": options}


class FakeTransport:
    def __init__(self, body):
        self.body = body
        self.calls = []

    def download(self, url):
        self.calls.append(url)
        return self.body

    def get(self, url, byte_range):
        self.calls.append((url, byte_range))
        start, end = byte_range
        end = min(end, len(self.body) - 1)
        return 206, f"bytes {start}-{end}/{len(self.body)}", self.body[start : end + 1]


def test_geojson_arbitrary_resource():
    data = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"name": "川"},
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[139, 35], [140, 36]],
                    },
                }
            ],
        }
    ).encode()
    transport = FakeTransport(data)
    with patch.object(preview, "Transport", return_value=transport):
        result = preview.generate(plan("geojson"))[0]
    assert result["kind"] == "vector"
    assert result["features"][0]["geometry"]["type"] == "LineString"
    assert result["rows"][0]["name"] == "川"
    assert transport.calls == ["https://example.test/data"]


def test_zip_shapefile_and_csv(tmp_path):
    shapefile = tmp_path / "river.shp"
    with fiona.open(
        shapefile,
        "w",
        driver="ESRI Shapefile",
        crs="EPSG:4326",
        schema={"geometry": "Point", "properties": {"name": "str"}},
    ) as out:
        out.write(
            {
                "geometry": {"type": "Point", "coordinates": (139, 35)},
                "properties": {"name": "a"},
            }
        )
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for item in tmp_path.iterdir():
            archive.write(item, f"river/{item.name}")
        archive.writestr("table.csv", "name,value\nx,42\n")
    with patch.object(
        preview, "Transport", return_value=FakeTransport(data.getvalue())
    ):
        result = preview.generate(plan("zip"))
    assert {item["kind"] for item in result} == {"vector", "table"}
    assert any(item.get("features") for item in result)
    with patch.object(
        preview, "Transport", return_value=FakeTransport(data.getvalue())
    ):
        result = preview.generate(
            plan("shapefile", archive="zip", entry_point="river/river.shp")
        )
    assert len(result) == 1
    assert result[0]["kind"] == "vector"


def test_zip_traversal_and_size(tmp_path):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("../escape.csv", "x")
    with pytest.raises(preview.PreviewError):
        preview.unpack_zip(data.getvalue(), tmp_path)
    assert not (tmp_path.parent / "escape.csv").exists()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("table.csv", "abc")
    with patch.object(preview, "MAX_EXPANDED", 2), pytest.raises(preview.PreviewError):
        preview.unpack_zip(data.getvalue(), tmp_path)


def legacy_zip(name):
    """Build a ZIP whose name is raw bytes without the UTF-8 flag."""
    placeholder = "x" * len(name)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr(placeholder, "name\nx\n")
    return data.getvalue().replace(placeholder.encode(), name)


@pytest.mark.parametrize("encoding", ["cp932", "utf-8"])
def test_zip_japanese_names_without_utf8_flag(tmp_path, encoding):
    # CP932 の「表」は2バイト目がバックスラッシュと同じ値になる。
    data = legacy_zip("資料/一覧表.csv".encode(encoding))
    [(path, fmt)] = preview.unpack_zip(data, tmp_path)
    assert path == tmp_path / "資料" / "一覧表.csv"
    assert fmt == "csv"


@pytest.mark.parametrize("name", ["表\\a.csv", "../表.csv"])
def test_zip_legacy_names_stay_checked(tmp_path, name):
    with pytest.raises(preview.PreviewError):
        preview.unpack_zip(legacy_zip(name.encode("cp932")), tmp_path)


def test_geotiff_range():
    with MemoryFile() as file:
        with file.open(
            driver="GTiff",
            width=32,
            height=32,
            count=1,
            dtype="uint8",
            crs="EPSG:4326",
            transform=from_origin(139, 36, 0.01, 0.01),
        ) as dataset:
            dataset.write(np.arange(1024, dtype=np.uint8).reshape(32, 32), 1)
        data = file.read()
    transport = FakeTransport(data)
    with patch.object(preview, "Transport", return_value=transport):
        result = preview.generate(plan("cog"))[0]
    assert result["kind"] == "image"
    assert result["image"]
    assert transport.calls[0][1] == (0, preview.RangeFile.chunk_size - 1)


def test_range_response_validation():
    class Bad(FakeTransport):
        def get(self, url, byte_range):
            return 206, "bytes 1-3/4", b"abc"

    with pytest.raises(preview.PreviewError):
        preview.RangeFile(Bad(b""), "https://example.test/data")


def test_public_address_validation():
    def answers(*addresses):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, 443))
            for host in addresses
        ]

    with (
        patch("socket.getaddrinfo", return_value=answers("8.8.8.8", "127.0.0.1")),
        pytest.raises(preview.PreviewError),
    ):
        preview.public_addr("example.test", 443)
    with (
        patch("socket.getaddrinfo", return_value=answers("10.0.0.1")),
        pytest.raises(preview.PreviewError),
    ):
        preview.public_addr("example.test", 443)
    with patch("socket.getaddrinfo", return_value=answers("8.8.8.8")):
        assert preview.public_addr("example.test", 443) == "8.8.8.8"


def test_tile_general_provider():
    image = io.BytesIO()
    Image.new("RGB", (256, 256)).save(image, format="PNG")
    transport = FakeTransport(image.getvalue())
    uri = "https://tiles.example.test/{z}/{x}/{y}.png"
    with patch.object(preview, "Transport", return_value=transport):
        result = preview.generate(plan("png", uri), longitude=0, latitude=0, zoom=3)[0]
    assert result["kind"] == "image"
    assert transport.calls == ["https://tiles.example.test/3/4/4.png"]


def test_wms_layer_list_and_map():
    uri = "https://wms.example.test/service"
    transport = FakeTransport(
        b"<WMT_MS_Capabilities><Capability><Layer><Name>rivers</Name></Layer></Capability></WMT_MS_Capabilities>"
    )
    with patch.object(preview, "Transport", return_value=transport):
        result = preview.generate(plan("wms", uri))[0]
    assert result["rows"] == [{"レイヤー名": "rivers"}]
    assert "REQUEST=GetCapabilities" in transport.calls[0]
    image = io.BytesIO()
    Image.new("RGB", (256, 256)).save(image, format="PNG")
    transport = FakeTransport(image.getvalue())
    with patch.object(preview, "Transport", return_value=transport):
        result = preview.generate(plan("wms", uri), layer="rivers")[0]
    assert result["kind"] == "image"
    assert "LAYERS=rivers" in transport.calls[0]


def test_csv_xlsx_and_gpkg(tmp_path):
    import pandas as pd

    frame = pd.DataFrame({"name": ["川"], "value": [3]})
    data = io.BytesIO()
    frame.to_excel(data, index=False)
    with patch.object(
        preview, "Transport", return_value=FakeTransport(data.getvalue())
    ):
        result = preview.generate(plan("xlsx"))[0]
    assert result["rows"][0]["name"] == "川"
    gpkg = tmp_path / "test.gpkg"
    with fiona.open(
        gpkg,
        "w",
        driver="GPKG",
        layer="places",
        crs="EPSG:4326",
        schema={"geometry": "Point", "properties": {"name": "str"}},
    ) as out:
        out.write(
            {
                "geometry": {"type": "Point", "coordinates": (139, 35)},
                "properties": {"name": "a"},
            }
        )
    with patch.object(
        preview, "Transport", return_value=FakeTransport(gpkg.read_bytes())
    ):
        result = preview.generate(plan("gpkg"))[0]
    assert result["features"]


def test_kml_and_mvt():
    import mapbox_vector_tile

    kml = b'<kml xmlns="http://www.opengis.net/kml/2.2"><Placemark><name>point</name><Point><coordinates>139,35</coordinates></Point></Placemark></kml>'
    with patch.object(preview, "Transport", return_value=FakeTransport(kml)):
        result = preview.generate(plan("kml"))[0]
    assert result["features"][0]["geometry"]["type"] == "Point"
    raw = mapbox_vector_tile.encode(
        {
            "name": "test",
            "features": [{"geometry": "POINT (100 200)", "properties": {}}],
        },
        default_options={"y_coord_down": True},
    )
    uri = "https://tiles.example.test/{z}/{x}/{y}.pbf"
    with patch.object(preview, "Transport", return_value=FakeTransport(raw)):
        result = preview.generate(plan("mvt", uri), longitude=0, latitude=0, zoom=2)[0]
    assert result["features"][0]["geometry"]["type"] == "Point"
    assert result["layers"] == ["test"]


def test_isolated_worker_local_parse():
    import os
    import subprocess
    import sys

    script = """
import io, json, sys
from playground import preview
class Fixture:
    def download(self, uri):
        return b'name,value\\na,1\\n'
preview.Transport = Fixture
preview.worker()
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        input=json.dumps({"plan": plan("csv")}),
        env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    response = json.loads(result.stdout)
    assert "error" not in response, response
    assert response["previews"][0]["rows"] == [{"name": "a", "value": "1"}]


def test_transport_redirect_rechecks_public_target():
    from unittest.mock import MagicMock

    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 302
    response.getheader.return_value = "http://169.254.169.254/metadata"
    with (
        patch(
            "playground.preview.public_addr",
            side_effect=["8.8.8.8", preview.PreviewError("blocked")],
        ) as validate,
        patch("http.client.HTTPSConnection", return_value=connection),
        pytest.raises(preview.PreviewError, match="blocked"),
    ):
        preview.Transport().download("https://example.test/file")
    assert validate.call_args_list[1].args[0] == "169.254.169.254"
    assert connection.request.call_count == 1


def test_transport_declared_size_limit():
    from unittest.mock import MagicMock

    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 200
    response.getheader.side_effect = (
        lambda name, default=None: str(preview.MAX_DOWNLOAD + 1)
        if name == "Content-Length"
        else default
    )
    with (
        patch("playground.preview.public_addr", return_value="8.8.8.8"),
        patch("http.client.HTTPSConnection", return_value=connection),
        pytest.raises(preview.PreviewError, match="32MiB"),
    ):
        preview.Transport().download("https://example.test/file")
    response.read1.assert_not_called()


@pytest.mark.skipif(
    not __import__("sys").platform.startswith("linux"), reason="Linux seccomp"
)
@pytest.mark.parametrize("external_overview", [False, True])
def test_range_worker_blocks_native_network(external_overview):
    import base64
    import os
    import subprocess
    import sys

    with MemoryFile() as file:
        with file.open(
            driver="GTiff",
            width=32,
            height=32,
            count=1,
            dtype="uint8",
            crs="EPSG:4326",
            transform=from_origin(139, 36, 0.01, 0.01),
        ) as dataset:
            dataset.write(np.arange(1024, dtype=np.uint8).reshape(32, 32), 1)
            if external_overview:
                dataset.update_tags(
                    ns="OVERVIEWS",
                    OVERVIEW_FILE="/vsicurl/http://127.0.0.1:8080/overview.tif",
                )
        body = base64.b64encode(file.read()).decode()
    script = """
import base64, errno, json, socket, sys
from playground import preview
data = base64.b64decode(sys.argv[1])
class Fixture:
    def get(self, url, byte_range):
        assert url == "https://example.test/data"
        start, end = byte_range
        end = min(end, len(data) - 1)
        return 206, f"bytes {start}-{end}/{len(data)}", data[start:end+1]
preview.Transport = Fixture
real = preview.raster_preview
def checked(*args, **kwargs):
    # Native library networking and Python socket creation fail before GDAL opens.
    try:
        socket.socket()
    except PermissionError as error:
        assert error.errno == errno.EPERM
    else:
        raise AssertionError("Parser network was not blocked")
    return real(*args, **kwargs)
preview.raster_preview = checked
preview.worker()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, body],
        input=json.dumps({"plan": plan("cog")}),
        env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    response = json.loads(result.stdout)
    if external_overview:
        assert "error" in response, response
    else:
        assert response["previews"][0]["kind"] == "image", response
