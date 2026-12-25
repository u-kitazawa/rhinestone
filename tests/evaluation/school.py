"""Measure Sapporo school retrieval independently of the 57 baseline searches."""

import json
from collections import Counter
from importlib import import_module
from pathlib import Path
from typing import Any

from .__main__ import Row, evaluate, queries, scenarios

DATASET = "8a1f5eb3-dca4-4ba5-8d84-cf6a31a56bff"
RESOURCE = "1a6f4420-2f9a-4f7c-9043-52b7cca64df9"


def elementary_points(frame: Any, case: dict[str, str]) -> int:
    """Count verified elementary school locations, including branch schools."""
    wards = {f"011{i:02d}" for i in range(1, 11)}
    selected = frame.loc[
        frame["行政区域コード"].isin(wards)
        & (frame["学校分類"] == "16001")
        & frame["名称"].astype("string").str.contains("小学校", regex=False, na=False)
        & (frame.geometry.geom_type == "Point")
        & ~frame.geometry.is_empty
    ]
    if not len(selected):
        return 0
    west, south, east, north = map(float, case["bbox"].split())
    points = selected.to_crs(4326).geometry
    return int((points.x.between(west, east) & points.y.between(south, north)).sum())


def describe(run: Row) -> Row:
    results = run["results"]
    rank = next(
        (
            i["rank"]
            for i in results
            if i["dataset"] == DATASET and i["resource"] == RESOURCE
        ),
        None,
    )
    # These explain an outcome of a finished search; they do not leave it open.
    complete = run["status"] in ("ok", "empty") and all(
        d["reason"] in {"empty_response", "format_excluded"}
        for d in run.get("diagnostics", [])
    )
    return {
        "provider": run["provider"],
        "query": run["query"],
        "status": run["status"],
        "error": run.get("error"),
        "diagnostics": run.get("diagnostics", []),
        "seconds": run["seconds"],
        "count": len(results),
        "formats": Counter(i["format"] or "unknown" for i in results),
        "target_rank": rank,
        "target_found": rank is not None if complete else None,
    }


def measure(baseline: list[Row] | None = None) -> list[Row]:
    case = next(c for c in scenarios() if c["id"] == "school")
    report: list[Row] = []
    for query in queries(case):
        for text in (case["text"], "学校"):
            for filtered in (True, False):
                variant = dict(query, text=text)
                if not filtered:
                    del variant["format"]
                if variant == query and baseline is not None:
                    (run,) = [
                        r
                        for r in baseline
                        if r["case"] == case
                        and r["query"] == json.loads(json.dumps(query))
                    ]
                else:
                    run = evaluate(case, variant, [])
                report.append(describe(run))
    return report


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument(
        "--geojson",
        type=Path,
        help="Local copy of the referenced Hokkaido school GeoJSON",
    )
    args = parser.parse_args()
    rows: list[Row] | None = None
    if args.baseline:
        with args.baseline.open(encoding="utf-8") as source:
            rows = [json.loads(line) for line in source]
    report: Row = {"dataset": DATASET, "resource": RESOURCE, "runs": measure(rows)}
    if args.geojson:
        case = next(c for c in scenarios() if c["id"] == "school")
        frame = import_module("pyogrio").read_dataframe(args.geojson)
        report["local_sample"] = {
            "rows": len(frame),
            "elementary_points": elementary_points(frame, case),
        }
    print(json.dumps(report, ensure_ascii=False, indent=2))
