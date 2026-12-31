import http.server
import io
import json
import runpy
import sys
import threading
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from rhinestone import Provider, _cli_data, cli, configure
from rhinestone.catalogs import Catalog
from rhinestone.errors import ResourceAccessError
from rhinestone.models import AccessPlan

_CATALOG = Catalog(
    (
        Provider(
            "local",
            "static",
            {
                "items": {
                    "park": {
                        "metadata": {"title": "公園\x1b[31m"},
                        "candidates": [
                            {
                                "uri": "https://example.org/park.geojson",
                                "format": "geojson",
                                "attributes": {"access_kind": "file"},
                            }
                        ],
                    }
                }
            },
        ),
    )
)


@pytest.fixture(autouse=True)
def local_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "BUILTIN", _CATALOG)


def _stdin(monkeypatch: pytest.MonkeyPatch, data: bytes) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))


def _search_json(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    assert cli.main(["search", "公園", "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def test_search_prints_sanitized_results(
    capsys: pytest.CaptureFixture[str],
) -> None:
    arguments = ["search", "公園", "--format", "geojson", "--provider", "local"]
    assert cli.main(arguments) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "1. 公園 [31m\n"
        "   提供元: local  形式: geojson\n"
        "   https://example.org/park.geojson\n"
        "1件\n"
    )
    assert captured.err == ""


def test_search_reports_diagnostics_on_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    bbox = ["search", "--bbox", "139", "35", "140", "36", "--provider", "local"]
    assert cli.main(bbox) == 0
    assert "診断 local: unsupported skipped_conditions=bbox" in capsys.readouterr().err


def test_plan_from_search_output_file_and_resource_stdin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    document = _search_json(capsys)
    assert document["diagnostics"] == []
    path = tmp_path / "results.json"
    path.write_text(json.dumps(document), encoding="utf-8-sig")
    expected = configure(catalog=_CATALOG).search("公園")[0].access_plan
    assert expected is not None

    assert cli.main(["plan", str(path), "--number", "1"]) == 0
    assert json.loads(capsys.readouterr().out) == expected.to_dict()

    _stdin(monkeypatch, json.dumps(document["results"][0]).encode())
    assert cli.main(["plan", "-"]) == 0
    assert json.loads(capsys.readouterr().out) == expected.to_dict()


@pytest.mark.parametrize(
    ("data", "arguments", "message"),
    [
        (b"not json", [], "JSONを読み込めません"),
        (b"[]", [], "object"),
        (b"{}", ["--number", "1"], "search --json の出力にだけ"),
        (b'{"results": {}}', [], "配列"),
        (b'{"results": []}', [], "--number で"),
        (b'{"results": []}', ["--number", "1"], "範囲"),
        (b"{}", [], "schema"),
    ],
)
def test_plan_rejects_invalid_input(
    data: bytes,
    arguments: list[str],
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _stdin(monkeypatch, data)
    assert cli.main(["plan", "-", *arguments]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert message in captured.err


def test_plan_reports_missing_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["plan", str(tmp_path / "missing.json")]) == 1
    assert "JSONを読み込めません" in capsys.readouterr().err


def test_json_output_is_utf8_on_other_locales(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buffer = io.BytesIO()
    stream = io.TextIOWrapper(buffer, encoding="cp932")
    monkeypatch.setattr(sys, "stdout", stream)
    assert cli.main(["search", "公園", "--json"]) == 0
    stream.flush()
    assert json.loads(buffer.getvalue().decode("utf-8"))["results"]


def test_providers_and_module_entry_point(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["providers"]) == 0
    assert capsys.readouterr().out == "local\n"
    monkeypatch.setattr(sys, "argv", ["rhinestone", "providers"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("rhinestone", run_name="__main__")
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == "local\n"


def test_json_output_to_a_stream_without_reconfigure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stream)
    assert cli.main(["search", "公園", "--json"]) == 0
    assert json.loads(stream.getvalue())["results"]


_FILES = {
    "/data.csv": "名称,住所\n公園,東京\n広場,大阪\n".encode("cp932"),
    "/data.tsv": b"a\tb\n1\t2\n",
    "/data.json": b'{\n"a": 1\n}\n',
    "/big.csv": b"a\n" + b"1\n" * 200_000,
    "/bad.csv": b"\x81\n",
    "/huge-field.csv": b'"' + b"x" * 200_000 + b'"\n',
}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path in {"/redirect", "/ftp"}:
            self.send_response(302)
            location = "/data.tsv" if self.path == "/redirect" else "ftp://x/y"
            self.send_header("Location", location)
            self.end_headers()
            return
        if self.path == "/page":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            return
        body = b"abc" if self.path == "/short" else _FILES.get(self.path)
        if body is None:
            self.send_error(404)
            return
        self.send_response(200)
        length = 10 if self.path == "/short" else len(body)
        self.send_header("Content-Length", str(length))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture(scope="module")
def server() -> Iterator[str]:
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def _plan(uri: str, file_format: str | None = "csv", **options: Any) -> AccessPlan:
    return AccessPlan("file", uri, file_format, options=options)


def _resource_file(
    tmp_path: Path, uri: str, file_format: str, capsys: pytest.CaptureFixture[str]
) -> str:
    data = _search_json(capsys)["results"][0]
    data["uri"] = data["access_plan"]["uri"] = uri
    data["format"] = data["access_plan"]["format"] = file_format
    data["media_type"] = data["access_plan"]["media_type"] = None
    path = tmp_path / "resource.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_download_saves_and_protects_existing_files(
    server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = _resource_file(tmp_path, f"{server}/data.tsv", "tsv", capsys)
    monkeypatch.chdir(tmp_path)

    assert cli.main(["download", path]) == 0
    assert capsys.readouterr().out == "data.tsv\n"
    assert (tmp_path / "data.tsv").read_bytes() == _FILES["/data.tsv"]

    assert cli.main(["download", path]) == 1
    assert "--force" in capsys.readouterr().err
    assert cli.main(["download", path, "--force", "-o", "data.tsv"]) == 0


def test_download_follows_http_redirects_and_names_the_file(
    server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    saved = _cli_data.download(_plan(f"{server}/redirect"), None, force=False)
    assert saved.name == "redirect"
    assert saved.read_bytes() == _FILES["/data.tsv"]
    assert _cli_data.file_name("https://example.org/a%2Fb.zip") == "a_b.zip"
    assert _cli_data.file_name("https://example.org/..") == "download"


@pytest.mark.parametrize("path", ["/short", "/missing", "/ftp", "/page"])
def test_failed_download_leaves_nothing(path: str, server: str, tmp_path: Path) -> None:
    with pytest.raises(ResourceAccessError):
        _cli_data.download(_plan(f"{server}{path}"), str(tmp_path / "out"), force=False)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "plan",
    [
        AccessPlan("file", "https://example.org/a", credential="key"),
        AccessPlan("service-query", "https://example.org/a"),
        _plan("https://example.org/{z}/{x}/{y}.png", "png"),
        _plan("https://example.org/wms", "wms"),
        _plan("file:///etc/passwd"),
    ],
)
def test_download_rejects_other_deliveries(plan: AccessPlan) -> None:
    with pytest.raises(ResourceAccessError):
        _cli_data.download(plan, None, force=False)


def test_preview_prints_table_rows(
    server: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _resource_file(tmp_path, f"{server}/data.csv", "csv", capsys)
    assert cli.main(["preview", path, "--rows", "1"]) == 0
    assert capsys.readouterr().out.split() == ["名称", "住所", "公園", "東京"]
    assert cli.main(["preview", path, "--rows", "0"]) == 1
    assert "--rows" in capsys.readouterr().err


def test_preview_reads_tsv_json_and_bounded_text(server: str) -> None:
    read = _cli_data.preview_text
    assert read(_plan(f"{server}/data.tsv"), "tsv", 5) == ["a\tb", "1\t2"]
    assert read(_plan(f"{server}/data.json"), "json", 2) == ["{", '"a": 1']
    assert read(_plan(f"{server}/big.csv"), "csv", 1) == ["a", "1"]
    assert read(_plan(f"{server}/data.csv", encoding="cp932"), "csv", 0) == [
        "名称\t住所"
    ]


@pytest.mark.parametrize(
    ("path", "options"),
    [
        ("/missing", {}),
        ("/bad.csv", {}),
        ("/data.csv", {"encoding": "no-such-codec"}),
        ("/huge-field.csv", {}),
        ("/data.csv", {"archive": "zip"}),
    ],
)
def test_preview_text_failures(path: str, options: dict[str, Any], server: str) -> None:
    with pytest.raises(ResourceAccessError):
        _cli_data.preview_text(_plan(f"{server}{path}", **options), "csv", 5)


class _App:
    def __init__(self, plan: AccessPlan, opened: object) -> None:
        self._plan = plan
        self._opened = opened

    def plan(self, resource: object) -> AccessPlan:
        return self._plan

    def open(self, value: object, library: str, *, runtime: object = None) -> object:
        return self._opened


class _Dataset:
    width, height, count, crs, bounds = 2, 3, 1, "EPSG:4326", (0, 1, 2, 3)

    def __enter__(self) -> "_Dataset":
        return self

    def __exit__(self, *args: object) -> None:
        pass


class _Frame:
    crs = "EPSG:4326"

    def __len__(self) -> int:
        return 7

    def head(self, rows: int) -> "_Frame":
        return self

    def to_string(self, max_colwidth: int) -> str:
        return "name\n公園"


def _preview(plan: AccessPlan, opened: object) -> list[str]:
    app: Any = _App(plan, opened)
    resource: Any = None
    return _cli_data.preview(app, resource, 1)


def test_preview_uses_user_owned_runtimes(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("rasterio", "pyogrio", "geopandas"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    raster = _preview(_plan("https://example.org/a.tif", "cog"), _Dataset())
    assert raster == [
        "サイズ: 2 x 3  バンド: 1",
        "CRS: EPSG:4326",
        "範囲: (0, 1, 2, 3)",
    ]
    vector = _preview(_plan("https://example.org/a", "geojson"), _Frame())
    assert vector == ["地物: 7件  CRS: EPSG:4326", "name", "公園"]
    service = AccessPlan("service-query", "https://example.org/api")
    assert _preview(service, [{"a": 1}, {"a": 2}]) == ["{'a': 1}"]
    assert _preview(service, {"a": 1}) == ["{'a': 1}"]


def test_preview_reports_unsupported_format_and_missing_library(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ResourceAccessError, match="download"):
        _preview(_plan("https://example.org/a.zip", "zip"), None)
    monkeypatch.setitem(sys.modules, "rasterio", None)
    with pytest.raises(ResourceAccessError, match="pip install rasterio"):
        _preview(_plan("https://example.org/a.tif", "geotiff"), None)


def test_credentials_come_from_the_environment() -> None:
    credentials = _cli_data.credentials_from_environment(
        {
            "RHINESTONE_CREDENTIAL_MLIT_DPF": "one",
            "RHINESTONE_CREDENTIAL_ODPT": "two",
            "RHINESTONE_CREDENTIAL_EMPTY": "",
            "OTHER": "x",
        }
    )
    assert {name: factory() for name, factory in credentials.items()} == {
        "mlit-dpf": "one",
        "odpt": "two",
    }
