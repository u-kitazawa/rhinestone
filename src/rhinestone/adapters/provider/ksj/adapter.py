"""National Land Numerical Information (国土数値情報) distributions.

MLIT publishes no listing API, so discovery reads a bundled index generated from
the official dataset pages by ``scripts/generate_ksj_index.py``. Searching never
contacts the site; only opening a selected Resource downloads its ZIP.
"""

import gzip
import json
import re
from collections.abc import Mapping
from functools import lru_cache
from importlib import resources
from typing import Any, NamedTuple, cast

from ...._search_diagnostics import (
    first_page_only,
    format_exclusions,
    is_unverified_format,
)
from ....errors import ConfigValidationError, ResourceNotFoundError
from ....models import (
    Metadata,
    Provenance,
    ProviderSearchResults,
    Reference,
    Resource,
    SearchQuery,
)
from ....resolution import resource_from_delivery
from ..base import ProviderAdapter

_DEFAULT_LIMIT = 50
# Everyday words for what a dataset's official definition covers but its title
# does not say, keyed by dataset code without the edition suffix.
_ALIASES: Mapping[str, str] = {
    "A27": "学区 通学区域",
    "A32": "学区 通学区域",
    "N02": "鉄道駅",
    "P14": "保育所",
    "P20": "避難所",
    "S12": "鉄道駅",
}
_PREFECTURE = re.compile(r"北海道|東京都|京都府|大阪府|.{2,3}県")


# dataset code, area, year, file name, URI, inner format, ZIP member, layer name
_Entry = tuple[str, str, int | None, str, str, str | None, str | None, str | None]


class KsjIndex(NamedTuple):
    generated: str
    datasets: Mapping[str, Mapping[str, Any]]
    files: tuple[_Entry, ...]


@lru_cache(maxsize=1)
def _bundled_index() -> KsjIndex:
    payload = resources.files("rhinestone").joinpath("catalogs/ksj_index.json.gz")
    data = json.loads(gzip.decompress(payload.read_bytes()))
    return KsjIndex(
        data["generated"],
        data["datasets"],
        tuple(tuple(entry) for entry in data["files"]),
    )


def _area_names(area: str) -> tuple[str, ...]:
    """Return index area labels covering a canonical name, narrowest first."""
    match = _PREFECTURE.match(area)
    if match is None:
        return (area, "全国")
    prefecture = match.group()
    label = prefecture if prefecture == "北海道" else prefecture[:-1]
    return (label, "全国")


def _aliases(code: str, layer: str | None) -> str:
    base = code.split("-")[0]
    # The railway archive also delivers track sections, which are not stations.
    if base == "N02" and layer is not None and "Station" not in layer:
        return ""
    return _ALIASES.get(base, "")


def _other_municipality(layer: str | None, area: str | None) -> bool:
    """Whether a per-municipality layer is outside the requested municipality."""
    if layer is None or area is None or not _PREFECTURE.match(layer):
        return False
    return not _PREFECTURE.fullmatch(area) and layer != area


def _identifier(entry: _Entry) -> str:
    """Layers of one ZIP share its URI, so they are told apart by member."""
    uri, member = entry[4], entry[6]
    return uri if member is None else f"{uri}#{member}"


class KsjAdapter(ProviderAdapter):
    """Select one distribution ZIP from the bundled official listing."""

    adapter_type = "ksj"
    search_conditions = frozenset({"text", "area", "format", "limit"})

    def __init__(self, endpoint: str, index: KsjIndex | None = None) -> None:
        super().__init__(get_json=lambda url, params: None, endpoint=endpoint)
        self._given_index = index

    @property
    def _index(self) -> KsjIndex:
        return _bundled_index() if self._given_index is None else self._given_index

    def load(self, reference: Reference) -> Resource:
        settings = self._reference_parameters(reference, resource_key="resource_id")
        identifier = self._required_string(settings, "resource_id")
        for entry in self._index.files:
            if _identifier(entry) == identifier:
                return self._resource(entry, reference.provider_id, {})
        raise ResourceNotFoundError(
            "The distribution is not in the bundled KSJ index; search again"
        )

    def search(
        self, query: SearchQuery
    ) -> tuple[Resource, ...] | ProviderSearchResults:
        unsupported = query.supplied_conditions - self.search_conditions
        if unsupported:
            raise ConfigValidationError(
                f"Unsupported KSJ search conditions: {', '.join(sorted(unsupported))}"
            )
        if query.limit == 0:
            return ()
        index = self._index
        terms = tuple(term.casefold() for term in (query.text or "").split())
        areas = () if query.area is None else _area_names(query.area)
        requested = {value.value for value in query.expanded_formats}
        matches: list[tuple[tuple[int, str, int, str], Any]] = []
        excluded: list[bool] = []
        for entry in index.files:
            code, area, year, name, _, format_name, _, layer = entry
            if areas and area not in areas or _other_municipality(layer, query.area):
                continue
            title = str(index.datasets[code]["title"])
            haystack = (
                f"国土数値情報 {code} {title} {area} {year}年 {name} {layer} "
                f"{_aliases(code, layer)}".casefold()
            )
            if not all(
                term in haystack or term.rstrip("都府県") == area for term in terms
            ):
                continue
            if query.format is not None:
                formats = {format_name or "zip"}
                if not formats & requested:
                    excluded.append(is_unverified_format(formats))
                    continue
            rank = areas.index(area) if areas else 0
            matches.append(((rank, title, -(year or 0), _identifier(entry)), entry))
        matches.sort(key=lambda item: item[0])
        limit = _DEFAULT_LIMIT if query.limit is None else query.limit
        parameters: dict[str, Any] = {
            key: value
            for key, value in (("text", query.text), ("area", query.area))
            if value is not None
        }
        found = tuple(
            self._resource(entry, self.adapter_type, parameters)
            for _, entry in matches[:limit]
        )
        diagnostics = format_exclusions(self.adapter_type, excluded)
        if query.limit is None and len(matches) > limit:
            diagnostics.append(first_page_only(self.adapter_type))
        if diagnostics:
            return ProviderSearchResults(found, tuple(diagnostics))
        return found

    def _resource(
        self,
        entry: _Entry,
        provider_id: str,
        query_parameters: Mapping[str, Any],
    ) -> Resource:
        code, area, year, name, uri, format_name, member, layer = entry
        identifier = _identifier(entry)
        dataset = self._index.datasets[code]
        terms = cast(str | None, dataset.get("terms"))
        raw = {
            "dataset_title": dataset["title"],
            "dataset_page": dataset["page"],
            "terms": terms,
            "area": area,
            "year": year,
            "file_name": name,
            "layer": layer,
            "index_generated": self._index.generated,
        }
        suffix = "" if year is None else f" {year}年"
        if layer is not None:
            suffix += f" {layer}"
        return resource_from_delivery(
            reference=Reference(
                provider_id,
                dataset_identifier=code,
                resource_identifier=identifier,
                parameters={"resource_id": identifier},
            ),
            uri=uri,
            format=format_name or "zip",
            media_type="application/zip",
            metadata=Metadata(
                title=f"国土数値情報 {dataset['title']} {area}{suffix}",
                publisher="国土交通省",
                # The first token is the license name; the rest are conditions.
                license=terms.split()[0] if terms else None,
                raw=raw,
            ),
            provenance=Provenance(
                provider=provider_id,
                dataset_identifier=code,
                resource_identifier=identifier,
                original_url=uri,
                query_parameters=query_parameters,
                adapter=self.adapter_type,
                raw=raw,
            ),
            kind="file",
            archive="zip",
            options={} if member is None else {"entry_point": member},
            # Some archives carry UTF-8 attributes without saying so.
            encoding="utf-8" if member and "utf-8/" in member.lower() else None,
        )
