"""Explicit live benchmark. Pytest never contacts the catalogs."""

import argparse
import csv
import json
import os
import platform
import subprocess
from collections import Counter
from datetime import datetime, timezone
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from math import ceil, isfinite
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any, cast
from urllib.parse import urlsplit

import rhinestone as rs

from .content import content_review
from .distributions import (
    HOST,
    LIMIT,
    STORAGE_HOSTS,
    DownloadError,
    VectorRuntime,
    download,
    exclusion,
    prepare_vector,
)

Row = dict[str, Any]
RASTERS = {
    "DSM": (rs.ProviderId.JAXA_AW3D_PREVIEW, (138.5, 35.2, 138.9, 35.6)),
    "HRLULC": (rs.ProviderId.JAXA_HRLULC_PREVIEW, (139.0, 35.0, 141.0, 37.0)),
    "PRECIP": (rs.ProviderId.JAXA_GSMAP_PREVIEW, (135.0, 30.0, 145.0, 40.0)),
}


def scenarios() -> list[dict[str, str]]:
    with (
        Path(__file__)
        .with_name("scenarios.csv")
        .open(encoding="utf-8", newline="") as f
    ):
        return list(csv.DictReader(f))


def queries(case: dict[str, str]) -> list[Row]:
    if case["geometry"] in RASTERS:
        provider, bbox = RASTERS[case["geometry"]]
        return [{"providers": [provider.value], "bbox": bbox, "limit": 10}]
    return [
        {
            "providers": [p.value],
            "text": case["text"],
            "area": case["area"],
            "format": (rs.FormatPreset.PYOGRIO,),
            "limit": 10,
        }
        for p in (rs.ProviderId.GEOSPATIAL_JP, rs.ProviderId.SEARCH_CKAN_JP)
    ]


def vector_review(
    case: dict[str, str],
    identifier: str | None,
    compatible: bool,
    bounds: list[float] | None,
) -> bool | None:
    if not compatible:
        return False
    if bounds is None:
        return None
    west, south, east, north = map(float, case["bbox"].split())
    x1, y1, x2, y2 = bounds
    if x2 < west or x1 > east or y2 < south or y1 > north:
        return False
    # Overlap alone cannot establish the theme or municipality.
    if (
        case["id"] == "park"
        and identifier
        in {
            "d94a1299-e0fb-4c9a-9a9f-aac7dcb97763",
            "bb9c7539-7c06-434f-979a-b371f6e806a4",
        }
        and west <= x1 <= x2 <= east
        and south <= y1 <= y2 <= north
    ):
        return True
    return None


def park_name_matches(frame: Any) -> int:
    # Conservative subset of the municipal register linked in README.md.
    names = {
        "にしなすの運動公園",
        "関谷南公園",
        "塩原運動公園",
        "烏ヶ森公園",
        "黒磯公園",
        "那珂川河畔公園",
        "那珂川河畔運動公園",
        "鳥野目河川公園",
        "東那須野公園",
        "山中新田児童公園",
        "とようらコミュニティ公園",
        "厚崎さわやか広場",
        "沓掛二丁目公園",
        "前弥六南町公園",
    }
    column = next((c for c in ("公園名", "名称", "Name") if c in frame.columns), None)
    if column is None:
        return 0
    return int(frame[column].astype("string").str.strip().isin(names).sum())


def confirmed_parks(frame: Any) -> bool:
    return bool(
        len(frame)
        and park_name_matches(frame) == len(frame)
        and frame.geometry.notna().all()
        and not frame.geometry.is_empty.any()
        and frame.geometry.geom_type.isin(["Point", "Polygon", "MultiPolygon"]).all()
    )


def inspect_content(
    resource: rs.Resource, query: Row, case: dict[str, str], runtime: Any = None
) -> Row:
    if "bbox" in query:
        rasterio = import_module("rasterio")
        ca = os.environ.get("CURL_CA_BUNDLE")
        options = {"CURL_CA_BUNDLE": ca} if ca else {}
        with (
            rasterio.Env(**options),
            cast(Any, resource.open("rasterio", runtime=rasterio)) as ds,
        ):
            if str(ds.crs) != "EPSG:4326":
                raise ValueError("Unexpected raster CRS")
            pixels = ds.read(
                1, window=ds.window(*query["bbox"]), out_shape=(64, 64), masked=True
            )
            valid = int(pixels.count())
            asset = resource.reference.parameters.get("asset_key")
            return {
                "asset": asset,
                "valid_pixels": valid,
                "review": valid > 0 and asset == case["geometry"],
            }
    frame: Any = resource.open("pyogrio", runtime=runtime or import_module("pyogrio"))
    shapes = sorted(set(frame.geometry[~frame.geometry.is_empty].geom_type.dropna()))
    compatible = any(
        s.removeprefix("Multi") in case["geometry"].split("|") for s in shapes
    )
    bounds: list[float] | None = None
    if frame.crs and shapes:
        box: list[float] = frame.to_crs(4326).total_bounds.tolist()
        if all(isfinite(v) for v in box):
            bounds = box
    verdict = vector_review(
        case, resource.provenance.resource_identifier, compatible, bounds
    )
    evidence: Row = {}
    reason = "known_distribution" if verdict else "insufficient_evidence"
    if verdict is False:
        reason = "outside_area" if compatible else "incompatible_geometry"
    elif verdict is None and bounds:
        decision = content_review(
            case,
            resource.provenance.resource_identifier,
            resource.provenance.dataset_identifier,
            frame,
            bounds,
        )
        if decision is not None:
            verdict, reason, evidence["evidence_rows"] = decision
    if verdict is None and case["id"] == "park" and bounds:
        west, south, east, north = map(float, case["bbox"].split())
        x1, y1, x2, y2 = bounds
        if west <= x1 <= x2 <= east and south <= y1 <= y2 <= north:
            matched = park_name_matches(frame)
            evidence["park_name_matches"] = matched
            if 0 < matched < len(frame):
                reason = "partial_park_names"
            elif confirmed_parks(frame):
                verdict, reason = True, "municipal_park_names"
    return {
        **evidence,
        "rows": len(frame),
        "geometry": shapes,
        "columns": list(frame.columns),
        "bounds_wgs84": bounds,
        "review": verdict,
        "review_reason": reason,
    }


def evaluate(case: dict[str, str], query: Row, hosts: list[str]) -> Row:
    run: Row = {
        "case": case,
        "query": query,
        "provider": query["providers"][0],
        "results": [],
    }
    start = perf_counter()
    try:
        results = rs.search(**query)
    except Exception as exc:
        run.update(status="search_error", error=type(exc).__name__)
        return run
    finally:
        run["seconds"] = perf_counter() - start
    run["diagnostics"] = [
        {
            "reason": d.reason,
            "failure": d.failure_type,
            "skipped": sorted(d.skipped_conditions),
        }
        for d in results.diagnostics
    ]
    run["status"] = next(
        (
            d.reason
            for d in results.diagnostics
            if d.reason
            in {
                "provider_failure",
                "area_resolution_failed",
                "missing_required",
                "partial_search",
            }
        ),
        "ok" if results else "empty",
    )
    for rank, r in enumerate(results, 1):
        url = urlsplit(r.uri)
        item: Row = {
            "rank": rank,
            "title": r.metadata.title,
            "format": r.format,
            "host": url.hostname,
            "dataset": r.provenance.dataset_identifier,
            "resource": r.provenance.resource_identifier,
            "path": url.path,
            "read": "skipped",
            "review": None,
        }
        run["results"].append(item)
        if url.scheme != "https" or url.hostname not in hosts:
            item["skip_reason"] = (
                "not_https" if url.scheme != "https" else "host_not_allowed"
            )
            continue
        started = perf_counter()
        try:
            runtime = None
            if url.hostname in STORAGE_HOSTS:
                item["skip_reason"] = "redirect_only"
                continue
            if url.hostname == HOST:
                reason = exclusion(url, r.format, r.metadata.raw)
                if reason:
                    item["skip_reason"] = reason
                    continue
                raw = r.provenance.raw.get("resource", {})
                size = raw.get("size")
                if type(size) is int and size > LIMIT:
                    item["skip_reason"] = "too_large"
                    continue
                body, reason = download(
                    url.path, storage_hosts=STORAGE_HOSTS.intersection(hosts)
                )
                if reason:
                    item["skip_reason"] = reason
                    continue
                item["bytes"] = len(body)
                body, reason = prepare_vector(url.path, body)
                if reason:
                    item["skip_reason"] = reason
                    continue
                runtime = VectorRuntime(r.uri, body)
            item.update(inspect_content(r, query, case, runtime))
            item["read"] = "ok"
        except Exception as exc:
            item.update(
                read="environment" if isinstance(exc, ImportError) else "error",
                error=f"HTTP_{exc.status}"
                if isinstance(exc, DownloadError)
                else type(exc).__name__,
                cause=type(exc.__cause__).__name__,
            )
        finally:
            item["read_seconds"] = perf_counter() - started
    return run


def summary(runs: list[Row]) -> Row:
    if any(
        i["review"] is not None and (type(i["review"]) is not bool or i["read"] != "ok")
        for r in runs
        for i in r["results"]
    ):
        raise ValueError(
            "Only successfully read candidates can be judged with true/false"
        )
    times = sorted(
        r["seconds"] for r in runs if r["status"] in ("ok", "empty", "partial_search")
    )
    items: list[Row] = [i for r in runs for i in r["results"]]
    hits = misses = 0
    for r in runs:
        top: list[Row] = r["results"][:10]
        if any(i["review"] is True for i in top):
            hits += 1
        elif r["status"] in ("ok", "empty") and all(i["review"] is False for i in top):
            misses += 1
    return {
        "search": Counter(r["status"] for r in runs),
        "median_s": median(times) if times else None,
        "p95_s": times[ceil(0.95 * len(times)) - 1] if times else None,
        "hit_at_10": {
            "hit": hits,
            "miss": misses,
            "unknown": len(runs) - hits - misses,
        },
        "returned": len(items),
        "read": Counter(i["read"] for i in items),
        "matched": sum(i["review"] is True for i in items),
        "rejected": sum(i["review"] is False for i in items),
        "unjudged": sum(i["review"] is None for i in items),
        "formats": {
            fmt: Counter(i["read"] for i in items if (i["format"] or "unknown") == fmt)
            for fmt in sorted({i["format"] or "unknown" for i in items})
        },
    }


def environment() -> Row:
    versions: Row = {}
    for name in ("rhinestone", "pyogrio", "geopandas", "rasterio"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = None
    return {
        "utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": versions,
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
    }


def main() -> None:
    cases = scenarios()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--case", action="append", choices=[c["id"] for c in cases])
    parser.add_argument(
        "--host",
        action="append",
        default=[],
        help="Read HTTPS results from this host (repeatable)",
    )
    parser.add_argument(
        "--score",
        action="store_true",
        help="Summarize existing JSONL without network access",
    )
    parser.add_argument(
        "--public",
        action="store_true",
        help="Omit paths, titles and column names from shared reports",
    )
    args = parser.parse_args()
    runs: list[Row] = []
    if args.score:
        with args.report.open(encoding="utf-8") as f:
            runs = [json.loads(line) for line in f]
    else:
        env = environment()
        with args.report.open("x", encoding="utf-8") as f:
            for case in cases:
                if args.case and case["id"] not in args.case:
                    continue
                for query in queries(case):
                    run = evaluate(case, query, args.host)
                    run.update(
                        environment=env, hosts=args.host, policy="vector-content-v8"
                    )
                    if args.public:
                        for item in run["results"]:
                            for key in ("path", "title", "columns"):
                                item.pop(key, None)
                    print(
                        json.dumps(run, ensure_ascii=False, allow_nan=False),
                        file=f,
                        flush=True,
                    )
                    runs.append(run)
    for provider in sorted({r["provider"] for r in runs}):
        print(
            provider,
            json.dumps(
                summary([r for r in runs if r["provider"] == provider]),
                ensure_ascii=False,
            ),
        )


if __name__ == "__main__":
    main()
