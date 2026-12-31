"""``rhinestone`` command: search the built-in catalog and export AccessPlans."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any, cast

from .api import Rhinestone, configure
from .catalogs import BUILTIN
from .errors import ConfigValidationError, RhinestoneError
from .models import Resource, SearchDiagnostic
from .representations import Format, FormatPreset
from .search import SearchResults

_FORMATS: dict[str, Format | FormatPreset] = {
    item.value: item for item in (*Format, *FormatPreset)
}
_DEFAULT_LIMIT = 5


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rhinestone",
        description="日本の公的・地理空間データを検索し、AccessPlanを取り出します。",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    search = commands.add_parser("search", help="組み込みの提供元を検索する")
    search.add_argument("text", nargs="?", help="検索語")
    search.add_argument("--area", help="行政区域の名称またはコード")
    search.add_argument(
        "--bbox", nargs=4, type=float, metavar=("WEST", "SOUTH", "EAST", "NORTH")
    )
    search.add_argument(
        "--format",
        action="append",
        choices=sorted(_FORMATS),
        help="形式（複数回指定するとOR条件）",
    )
    search.add_argument(
        "--provider",
        action="append",
        help="提供元ID（複数指定可。省略時は全提供元）",
    )
    search.add_argument(
        "--limit",
        type=int,
        default=_DEFAULT_LIMIT,
        help="提供元ごとの最大件数（既定: %(default)s）",
    )
    search.add_argument("--json", action="store_true", help="JSONで出力する")

    plan = commands.add_parser("plan", help="ResourceのAccessPlanをJSONで出力する")
    plan.add_argument("file", help="search --json の出力かResourceのJSON。-は標準入力")
    plan.add_argument(
        "--number", type=int, help="search --json の結果から選ぶ番号（1始まり）"
    )

    commands.add_parser("providers", help="提供元IDを一覧する")
    return parser


def _printable(value: str) -> str:
    """Keep provider text on one line and free of terminal control sequences."""
    return "".join(c if c.isprintable() else " " for c in value)


def _write_json(value: Any) -> None:
    # Portable JSON is UTF-8 even where the console locale is not (e.g. cp932).
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8")
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _diagnostic_to_dict(item: SearchDiagnostic) -> dict[str, Any]:
    return {
        "source_id": item.source_id,
        "reason": item.reason,
        "skipped_conditions": sorted(item.skipped_conditions),
        "missing_conditions": sorted(item.missing_conditions),
        "failure_type": item.failure_type,
        "resource_identifier": item.resource_identifier,
        "detail": item.detail,
        "excluded_count": item.excluded_count,
    }


def _diagnostic_line(item: SearchDiagnostic) -> str:
    fields = _diagnostic_to_dict(item)
    del fields["source_id"], fields["reason"]
    details = " ".join(
        f"{key}={','.join(cast(list[str], value)) if isinstance(value, list) else value}"
        for key, value in fields.items()
        if value not in (None, [])
    )
    return _printable(f"診断 {item.source_id}: {item.reason} {details}".rstrip())


def _print_results(results: SearchResults) -> None:
    for number, resource in enumerate(results, start=1):
        print(f"{number}. {_printable(resource.title)}")
        print(f"   提供元: {resource.discovered_by}  形式: {resource.format or '不明'}")
        print(f"   {_printable(resource.uri)}")
    print(f"{len(results)}件")
    for item in results.diagnostics:
        print(_diagnostic_line(item), file=sys.stderr)


def _search(app: Rhinestone, args: argparse.Namespace) -> None:
    results = app.search(
        text=args.text,
        area=args.area,
        bbox=None if args.bbox is None else tuple(args.bbox),
        format=None
        if args.format is None
        else tuple(_FORMATS[name] for name in args.format),
        providers=args.provider,
        limit=args.limit,
    )
    if not args.json:
        _print_results(results)
        return
    _write_json(
        {
            "results": [resource.to_dict() for resource in results],
            "diagnostics": [_diagnostic_to_dict(d) for d in results.diagnostics],
        }
    )


def _read_resource(path: str, number: int | None) -> Resource:
    try:
        if path == "-":
            raw = sys.stdin.buffer.read()
        else:
            with open(path, "rb") as stream:
                raw = stream.read()
        data: Any = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError) as error:
        raise ConfigValidationError(f"JSONを読み込めません: {error}") from error
    if not isinstance(data, dict):
        raise ConfigValidationError("JSONのトップレベルはobjectである必要があります")
    document = cast(dict[str, Any], data)
    if "results" not in document:
        if number is not None:
            raise ConfigValidationError(
                "--number は search --json の出力にだけ指定できます"
            )
        return Resource.from_dict(document)
    results: Any = document["results"]
    if not isinstance(results, list):
        raise ConfigValidationError("results は配列である必要があります")
    items = cast(list[Any], results)
    if number is None:
        raise ConfigValidationError("--number で結果の番号を指定してください")
    if not 1 <= number <= len(items):
        raise ConfigValidationError(
            f"--number は1から{len(items)}の範囲で指定してください"
        )
    return Resource.from_dict(items[number - 1])


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface and return its exit status."""
    args = _parser().parse_args(argv)
    try:
        if args.command == "providers":
            for provider in BUILTIN:
                print(provider.id)
            return 0
        app = configure(catalog=BUILTIN)
        if args.command == "search":
            _search(app, args)
        else:
            _write_json(app.plan(_read_resource(args.file, args.number)).to_dict())
    except RhinestoneError as error:
        print(f"rhinestone: {_printable(str(error))}", file=sys.stderr)
        return 1
    return 0
