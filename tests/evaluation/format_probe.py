"""Manual comparison of CKAN format facets, missing-format filters and paging."""

import argparse
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from time import perf_counter
from typing import Any

from rhinestone import FormatPreset
from rhinestone._http import get_json
from rhinestone.adapters.provider.base import JsonGetter
from rhinestone.adapters.provider.search_ckan_jp import SearchCkanJpAdapter
from rhinestone.models import ProviderSearchResults, Resource, SearchQuery

MISSING_FORMAT = "-res_format:[* TO *]"


def _keys(items: Sequence[Resource]) -> list[tuple[str | None, ...]]:
    return [
        (
            item.discovery.provenance.original_url if item.discovery else None,
            item.provenance.dataset_identifier,
            item.provenance.resource_identifier,
            item.uri,
        )
        for item in items
    ]


def probe(text: str, fetch: JsonGetter, *, verify: bool = False) -> dict[str, Any]:
    """Repeat the query with a dataset-level filter only after a partial search."""
    query = SearchQuery(text=text, format=(FormatPreset.PYOGRIO,), limit=10)
    calls = 0
    first: Mapping[str, Any] | None = None

    def request(url: str, params: Mapping[str, Any]) -> Mapping[str, Any]:
        nonlocal first, calls
        if not params.get("start") and "fq" not in params and first is not None:
            return first
        calls += 1
        response: Mapping[str, Any] = fetch(url, params)
        if first is None:
            first = response
        return response

    def missing(url: str, params: Mapping[str, Any]) -> Mapping[str, Any]:
        return request(url, {**params, "fq": MISSING_FORMAT})

    adapter = SearchCkanJpAdapter(get_json=request)
    start = perf_counter()
    initial = adapter.search(replace(query, use_format_facets=True))
    partial = isinstance(initial, ProviderSearchResults) and any(
        d.reason == "partial_search" for d in initial.diagnostics
    )
    report: dict[str, Any] = {
        "text": text,
        "partial": partial,
        "initial_count": len(initial),
        "initial_seconds": perf_counter() - start,
        "initial_calls": calls,
    }
    candidates = (
        SearchCkanJpAdapter(get_json=missing).search(query) if partial else initial
    )
    report.update(
        seconds=perf_counter() - start, calls=calls, candidates=len(candidates)
    )
    if verify:
        try:
            baseline = adapter.search(query) if partial else initial
        except Exception as exc:
            report["verification_error"] = type(exc).__name__
            return report
        expected, actual = _keys(baseline), _keys(candidates)
        report.update(
            baseline=len(expected),
            same_order=expected == actual,
            missing=(Counter(expected) - Counter(actual)).total(),
            extra=(Counter(actual) - Counter(expected)).total(),
        )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text", nargs="+")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    for text in args.text:
        try:
            report = probe(text, get_json, verify=args.verify)
        except Exception as exc:
            report = {"text": text, "error": type(exc).__name__}
        print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
