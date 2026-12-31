import io
import json
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest

from rhinestone import Provider, cli, configure
from rhinestone.catalogs import Catalog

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
