"""Data download and bounded preview behind the ``rhinestone`` command."""

from __future__ import annotations

import csv
import importlib
import io
from collections.abc import Mapping
from itertools import islice
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from .api import Rhinestone
from .errors import ConfigValidationError, ResourceAccessError
from .models import AccessPlan, Resource
from .representations import FORMAT_CATEGORIES, canonical_format

_TIMEOUT_SECONDS = 30
_CHUNK = 64 * 1024
_TEXT_LIMIT = 256 * 1024
_HTTP = frozenset({"http", "https"})


class _HttpOnlyRedirects(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        if urlsplit(newurl).scheme.lower() not in _HTTP:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_url(url: str) -> Any:
    request = Request(url, headers={"User-Agent": "rhinestone"})
    response = build_opener(_HttpOnlyRedirects()).open(
        request, timeout=_TIMEOUT_SECONDS
    )
    # Maintenance and login pages arrive as 200 responses in place of the file.
    if response.headers.get_content_type() == "text/html":
        response.close()
        raise ResourceAccessError(
            "配布元がファイルではなくHTMLページを返しました"
            "（メンテナンス中や認証画面の可能性があります）: " + url
        )
    return response


def _require_plain_file(plan: AccessPlan) -> None:
    """Accept only delivery that a single unauthenticated GET can retrieve."""
    if plan.credential is not None:
        raise ResourceAccessError("認証が必要な配布はダウンロードできません")
    if (
        plan.kind == "service-query"
        or canonical_format(plan.format) in {"wms", "wfs", "ogc-api-features", "api"}
        or "tile" in plan.options
        or "{z}" in plan.uri
    ):
        raise ResourceAccessError("サービスやタイルの配布はダウンロードできません")
    if urlsplit(plan.uri).scheme.lower() not in _HTTP:
        raise ResourceAccessError("HTTP(S)以外の配布先はダウンロードできません")


def file_name(url: str) -> str:
    name = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    name = "".join(
        c if c.isprintable() and c not in '/\\:*?"<>|' else "_" for c in name
    )
    return name if name.strip(". ") else "download"


def download(plan: AccessPlan, output: str | None, *, force: bool) -> Path:
    """Save the file named by ``plan``, leaving no partial file behind."""
    _require_plain_file(plan)
    target = Path(output if output is not None else file_name(plan.uri))
    if target.exists() and not force:
        raise ConfigValidationError(
            f"{target} は既にあります。上書きするには --force を指定してください"
        )
    partial = target.parent / f".{uuid4().hex}.part"
    try:
        with _open_url(plan.uri) as response:
            expected = response.headers.get("Content-Length")
            received = 0
            with partial.open("xb") as stream:
                while chunk := response.read(_CHUNK):
                    received += len(chunk)
                    stream.write(chunk)
        if expected is not None and received != int(expected):
            raise ResourceAccessError("受信が途中で終了しました")
        partial.replace(target)
    except (OSError, ValueError) as error:
        raise ResourceAccessError(f"ダウンロードできません: {error}") from error
    finally:
        partial.unlink(missing_ok=True)
    return target


def _library(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ImportError as error:
        raise ResourceAccessError(
            f"プレビューには {name} が必要です。pip install {name} で導入してください"
        ) from error


def preview_text(plan: AccessPlan, file_format: str, rows: int) -> list[str]:
    _require_plain_file(plan)
    if "archive" in plan.options:
        raise ResourceAccessError("ZIP内の表やJSONはプレビューできません")
    try:
        with _open_url(plan.uri) as response:
            data: bytes = response.read(_TEXT_LIMIT + 1)
    except (OSError, ValueError) as error:
        raise ResourceAccessError(f"データを取得できません: {error}") from error
    truncated = len(data) > _TEXT_LIMIT
    data = data[:_TEXT_LIMIT]
    if truncated and b"\n" in data:
        data = data[: data.rindex(b"\n") + 1]
    encodings = ("utf-8-sig", "cp932")
    declared = plan.options.get("encoding")
    if isinstance(declared, str):
        encodings = (declared,)
    for encoding in encodings:
        try:
            text = data.decode(encoding)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    else:
        raise ResourceAccessError("文字コードを判定できません")
    if file_format == "json":
        lines = text.splitlines()
        # Minified JSON is a single very long line.
        return [line[:2000] for line in lines[:rows]]
    delimiter = "\t" if file_format == "tsv" else ","
    try:
        records = list(
            islice(csv.reader(io.StringIO(text), delimiter=delimiter), rows + 1)
        )
    except csv.Error as error:
        raise ResourceAccessError(f"表として読めません: {error}") from error
    return ["\t".join(record) for record in records]


def preview(app: Rhinestone, resource: Resource, rows: int) -> list[str]:
    """Return a few human-readable lines describing the delivered data."""
    plan = app.plan(resource)
    file_format = canonical_format(plan.format) or ""
    if plan.kind == "service-query":
        data = app.open(plan, "json-service")
        items: Any = data if isinstance(data, list) else [data]
        return [str(item)[:2000] for item in cast(list[object], items)[:rows]]
    if file_format in {"csv", "tsv", "json"}:
        return preview_text(plan, file_format, rows)
    if file_format in {"geotiff", "cog"}:
        rasterio = _library("rasterio")
        with cast(Any, app.open(resource, "rasterio", runtime=rasterio)) as dataset:
            return [
                f"サイズ: {dataset.width} x {dataset.height}  バンド: {dataset.count}",
                f"CRS: {dataset.crs}",
                f"範囲: {tuple(dataset.bounds)}",
            ]
    if FORMAT_CATEGORIES.get(file_format) == "vector":
        _library("geopandas")
        pyogrio = _library("pyogrio")
        frame = cast(Any, app.open(resource, "pyogrio", runtime=pyogrio))
        table: str = frame.head(rows).to_string(max_colwidth=40)
        return [f"地物: {len(frame)}件  CRS: {frame.crs}", *table.splitlines()]
    raise ResourceAccessError(
        f"形式 {plan.format or '不明'} はプレビューできません。"
        "download で保存して確認してください"
    )


def credentials_from_environment(
    environment: Mapping[str, str],
) -> dict[str, Any]:
    """Map ``RHINESTONE_CREDENTIAL_<NAME>`` variables to credential factories."""
    prefix = "RHINESTONE_CREDENTIAL_"
    return {
        key[len(prefix) :].lower().replace("_", "-"): (lambda value=value: value)
        for key, value in environment.items()
        if key.startswith(prefix) and value
    }
