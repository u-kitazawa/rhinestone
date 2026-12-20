"""Rebuild coverage and the manual review queue offline from public JSONL."""

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

Row = dict[str, Any]


def audit(runs: list[Row]) -> Row:
    counts: Counter[tuple[str, ...]] = Counter()
    pending: list[Row] = []
    decisions: list[Row] = []
    for run in runs:
        for item in run["results"]:
            state = item["read"]
            reason = item.get("skip_reason") or item.get("error") or ""
            if state == "skipped" and not reason:
                reason = (
                    "host_not_allowed"
                    if item.get("host") not in run["hosts"]
                    else "unrecorded"
                )
            counts[
                run["provider"],
                item.get("host") or "unknown",
                item.get("format") or "unknown",
                state,
                reason,
            ] += 1
            if state != "ok":
                continue
            reason = item.get("review_reason")
            if reason is None:
                if item["review"] is None:
                    reason = "insufficient_evidence"
                elif "valid_pixels" in item and "asset" in item:
                    reason = "raster_asset_and_pixels"
                else:
                    reason = "unrecorded"
            entry: Row = {
                "case": run["case"]["id"],
                "provider": run["provider"],
                "resource": item.get("resource"),
                "rank": item["rank"],
                "reason": reason,
                "rows": item.get("rows"),
            }
            if item["review"] is None:
                pending.append(
                    dict(
                        entry,
                        park_name_matches=item.get("park_name_matches"),
                        geometry=item.get("geometry"),
                        bounds_wgs84=item.get("bounds_wgs84"),
                    )
                )
            else:
                decisions.append(
                    dict(
                        entry,
                        review=item["review"],
                        evidence_rows=item.get("evidence_rows"),
                    )
                )
    fields = ("provider", "host", "format", "read", "reason")
    return {
        "coverage": [
            dict(zip(fields, key), count=n) for key, n in sorted(counts.items())
        ],
        "manual_review": pending,
        "decisions": decisions,
        "read_seconds": sum(
            i.get("read_seconds", 0) for r in runs for i in r["results"]
        ),
    }


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8") as f:
        print(json.dumps(audit([json.loads(line) for line in f]), indent=2))
