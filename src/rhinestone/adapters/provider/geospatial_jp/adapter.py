"""Provider-local discovery for G Spatial Information Center CKAN datasets."""

from collections.abc import Iterator, Mapping
from dataclasses import replace
from itertools import zip_longest
from typing import Any, cast

from ...._search_diagnostics import (
    empty_response,
    first_page_only,
    format_exclusions,
)
from ....errors import (
    ConfigValidationError,
    ProviderMetadataError,
    ProviderResponseError,
)
from ....models import (
    ProviderSearchResults,
    Reference,
    Resource,
    SearchDiagnostic,
    SearchQuery,
)
from ....registry import CredentialRegistry
from ....security import DestinationPolicy
from ...knowledge._japan_administrative_areas import JAPAN_ADMINISTRATIVE_AREAS
from .._ckan import CkanClient, search_results
from .._ckan_resources import (
    filtered_resource_package,
    package_objects,
    resource_objects,
)
from ..base import JsonObject, JsonTransport, ProviderAdapter

# These are regional relationships, not assumptions about indexed Solr fields.
_REGIONS = {
    "北海道": ("北海道",),
    "東北": ("青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県"),
    "関東": ("茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県"),
    "中部": (
        "新潟県",
        "富山県",
        "石川県",
        "福井県",
        "山梨県",
        "長野県",
        "岐阜県",
        "静岡県",
        "愛知県",
    ),
    "関西": ("三重県", "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県"),
    "中国": ("鳥取県", "島根県", "岡山県", "広島県", "山口県"),
    "四国": ("徳島県", "香川県", "愛媛県", "高知県"),
    "九州": (
        "福岡県",
        "佐賀県",
        "長崎県",
        "熊本県",
        "大分県",
        "宮崎県",
        "鹿児島県",
        "沖縄県",
    ),
}

# Use verified, prefecture-qualified aliases rather than deleting any text up
# to 郡. This leaves names such as 郡山市 intact and avoids cross-prefecture aliases.
_PROVIDER_AREA_NAMES = {
    area.canonical_name: alias
    for area in JAPAN_ADMINISTRATIVE_AREAS
    for alias in area.aliases
    if "郡" in area.canonical_name
    and "郡" not in alias
    and any(
        area.canonical_name.startswith(prefecture) and alias.startswith(prefecture)
        for names in _REGIONS.values()
        for prefecture in names
    )
}


def _provider_area_name(value: str) -> str:
    normalized = value.replace("_", "")
    return _PROVIDER_AREA_NAMES.get(normalized, normalized)


def _literal(value: str) -> str:
    """Quote user text as a Solr literal, including embedded quotes/backslashes."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _partial_term(value: str, *, descriptions: bool = False) -> str:
    """Match a literal substring in the selected fields, not Solr user syntax."""
    escaped = "".join(
        "\\" + character if character in '+-!():^[]"{}~*?|&/\\' else character
        for character in value
    )
    pattern = "*" + escaped + "*"
    fields = ("title_string", "tags")
    if descriptions:
        fields += ("notes", "res_description")
    return "(" + " OR ".join(f"{field}:{pattern}" for field in fields) + ")"


def _tags(package: JsonObject) -> frozenset[str]:
    values = package.get("tags", ())
    if not isinstance(values, list | tuple):
        return frozenset()
    tags: set[str] = set()
    for item in cast(tuple[Any, ...], values):
        if isinstance(item, Mapping):
            name = cast(JsonObject, item).get("name")
            if isinstance(name, str):
                tags.add(name)
    return frozenset(tags)


def _area_priority(package: JsonObject, area: str | None) -> int:
    if area is None:
        return 0
    values = set(_tags(package))
    declared = package.get("area")
    if isinstance(declared, str):
        values.update(value.strip() for value in declared.split(",") if value.strip())
    # Normalize only the documented prefecture_municipality separator.
    normalized = {_provider_area_name(value) for value in values}
    area = _provider_area_name(area)
    if area in normalized:
        return 0
    prefecture = next(
        (
            name
            for names in _REGIONS.values()
            for name in names
            if area.startswith(name)
        ),
        None,
    )
    if prefecture is not None:
        if prefecture in normalized or (
            area == prefecture
            and any(value.startswith(prefecture) for value in normalized)
        ):
            return 1
        regions = {name for name, names in _REGIONS.items() if prefecture in names}
        if normalized & (regions | {name + "地方" for name in regions}):
            return 2
    if normalized & {"全国", "日本全国"}:
        return 3
    # Unknown or unrelated metadata cannot verify a regional candidate.
    return 4


def _area_searches(
    area: str, text: str
) -> tuple[tuple[tuple[dict[str, str], frozenset[int]], ...], ...]:
    """Build scoped field/text searches with verifiable regional relationships."""
    area = _provider_area_name(area)
    prefecture = next(
        (
            name
            for names in _REGIONS.values()
            for name in names
            if area.startswith(name)
        ),
        None,
    )

    def searches(
        names: tuple[str, ...], priorities: frozenset[int], prefix: str | None = None
    ) -> tuple[tuple[dict[str, str], frozenset[int]], ...]:
        clauses = [
            f"{field}:{_literal(name)}" for field in ("area", "tags") for name in names
        ]
        if prefix is not None:
            # Prefix comes from the administrative snapshot, never user syntax.
            clauses.extend(f"{field}:{prefix}_*" for field in ("area", "tags"))
        regional_text = " OR ".join(_literal(name) for name in names)
        if len(names) > 1:
            regional_text = "(" + regional_text + ")"
        return (
            ({"q": text, "fq": "(" + " OR ".join(clauses) + ")"}, priorities),
            ({"q": text + " AND " + regional_text}, priorities),
        )

    names = (area,)
    if prefecture is not None and area != prefecture:
        names = (prefecture + "_" + area[len(prefecture) :], area)
    groups = [
        searches(
            names,
            frozenset({0, 1}) if area == prefecture else frozenset({0}),
            prefecture if area == prefecture else None,
        )
    ]
    if prefecture is not None:
        if area != prefecture:
            groups.append(searches((prefecture,), frozenset({1})))
        region = next(name for name, names in _REGIONS.items() if prefecture in names)
        groups.append(searches((region, region + "地方"), frozenset({2})))
    groups.append(searches(("全国", "日本全国"), frozenset({3})))
    return tuple(groups)


_SearchStage = tuple[tuple[dict[str, str], frozenset[int]], ...]


def _compact_area_query(text: str, stages: tuple[_SearchStage, ...]) -> str:
    """Factor out repeated text from the union of the existing regional routes."""
    region_clauses = [
        params["fq"] if "fq" in params else params["q"][len(text) + len(" AND ") :]
        for stage in stages
        for params, _ in stage
    ]
    return f"({text}) AND (" + " OR ".join(region_clauses) + ")"


class GeospatialJpAdapter(ProviderAdapter):
    """Rank G Spatial candidates locally while retaining resource-level results.

    Title/tag matches precede description-assisted matches. Within each pass,
    area filters run from the requested area to containing regions and Japan.
    No unrestricted text search is added when an area is specified. Resource
    expansion is round-robin within each page, after format matching.
    """

    adapter_type = "geospatial-jp"
    search_conditions = frozenset({"text", "area", "format", "limit"})
    area_text_fallback = True

    def __init__(
        self,
        get_json: JsonTransport,
        endpoint: str | None = None,
        credential: str | None = None,
        credential_header: str | None = None,
        credential_scheme: str | None = None,
        credentials: CredentialRegistry | None = None,
        destination_policy: DestinationPolicy | None = None,
        provider_id: str | None = None,
    ) -> None:
        super().__init__(
            get_json=get_json,
            endpoint=endpoint,
            credential=credential,
            credential_header=credential_header,
            credential_scheme="" if credential_scheme is None else credential_scheme,
            credentials=credentials,
            destination_policy=destination_policy,
            provider_id=provider_id,
        )
        self._ckan = CkanClient(self._request, self.adapter_type)

    def load(self, reference: Reference) -> Resource:
        settings = self._reference_parameters(reference, resource_key="resource_id")
        endpoint = self._endpoint_from(settings)
        resource_id = self._required_string(settings, "resource_id")
        resource = self._ckan.load(reference, endpoint, resource_id)
        return replace(
            resource,
            provenance=replace(
                resource.provenance,
                provider=self.adapter_type,
                adapter=self.adapter_type,
            ),
            access_plan=(
                None
                if resource.access_plan is None
                else replace(resource.access_plan, provider=self.adapter_type)
            ),
        )

    def search(
        self, query: SearchQuery
    ) -> tuple[Resource, ...] | ProviderSearchResults:
        endpoint = self._endpoint_from({}, self._endpoint)
        unsupported = query.supplied_conditions - self.search_conditions
        if unsupported:
            raise ConfigValidationError(
                f"Unsupported G Spatial search conditions: {', '.join(sorted(unsupported))}"
            )
        if query.limit == 0:
            return ()
        terms = tuple(dict.fromkeys((query.text or "").split()))
        # Explicit AND avoids depending on the site's default whitespace operator.
        primary = " AND ".join(_partial_term(term) for term in terms) or "*:*"
        queries = [primary]
        if terms:
            expanded = " AND ".join(
                _partial_term(term, descriptions=True) for term in terms
            )
            # Exclude normal matches at the API, including ones outside the first
            # page. The actual q stored in provenance distinguishes the passes.
            queries.append(f"{expanded} AND NOT ({primary})")
        seen_packages: set[str] = set()
        seen_resources: set[str] = set()
        found: list[Resource] = []
        diagnostics: list[SearchDiagnostic] = []
        excluded: dict[object, bool] = {}
        received = 0
        incomplete = False

        def finish() -> tuple[Resource, ...] | ProviderSearchResults:
            return search_results(
                found,
                [
                    *diagnostics,
                    *format_exclusions(self.adapter_type, excluded.values()),
                ],
            )

        for stage, prefetched in self._search_stages(endpoint, query, queries, terms):
            offsets = [0] * len(stage)
            active = [True] * len(stage)
            while any(active):
                candidates: list[tuple[JsonObject, dict[str, Any]]] = []
                for index, (params, priorities) in enumerate(stage):
                    if not active[index]:
                        continue
                    request = {**params, "rows": 100, "start": offsets[index]}
                    response = (
                        prefetched
                        if prefetched is not None
                        else self._object(
                            self._ckan.action(endpoint, "package_search", request),
                            "G Spatial search result",
                        )
                    )
                    packages = package_objects(
                        response.get("results"), self.adapter_type, diagnostics
                    )
                    count = response.get("count")
                    if type(count) is not int or count < 0:
                        raise ProviderResponseError(
                            "G Spatial count must be an integer"
                        )
                    if not packages and offsets[index] < count:
                        raise ProviderResponseError(
                            "G Spatial page is empty before its count"
                        )
                    received += max(len(packages), count)
                    offsets[index] += len(packages)
                    active[index] = offsets[index] < count
                    for package in packages:
                        if package is None:
                            continue
                        if _area_priority(package, query.area) not in priorities:
                            continue
                        identifier = package.get("id")
                        if not isinstance(identifier, str) or not identifier.strip():
                            diagnostics.append(
                                SearchDiagnostic(
                                    source_id=self.adapter_type,
                                    skipped_conditions=frozenset(),
                                    reason="item_skipped",
                                    detail="missing_dataset_id",
                                )
                            )
                            continue
                        if identifier in seen_packages:
                            continue
                        seen_packages.add(identifier)
                        candidates.append((package, request))
                candidates.sort(
                    key=lambda item: (
                        _area_priority(item[0], query.area),
                        -len(_tags(item[0]) & set(terms)),
                    )
                )
                groups: list[list[Resource]] = []
                for package, request in candidates:
                    group: list[Resource] = []
                    resources = resource_objects(
                        package.get("resources"), self.adapter_type, diagnostics
                    )
                    safe_package = filtered_resource_package(package, resources)
                    for resource in resources:
                        item = self._ckan.search_resource_result(
                            safe_package,
                            resource,
                            endpoint,
                            query,
                            diagnostics,
                            excluded,
                        )
                        if item is None:
                            continue
                        identifier = self._required_string(resource, "id")
                        if identifier in seen_resources:
                            continue
                        seen_resources.add(identifier)
                        group.append(
                            replace(
                                item,
                                provenance=replace(
                                    item.provenance,
                                    provider=self.adapter_type,
                                    adapter=self.adapter_type,
                                    query_parameters=request,
                                ),
                                access_plan=(
                                    None
                                    if item.access_plan is None
                                    else replace(
                                        item.access_plan, provider=self.adapter_type
                                    )
                                ),
                            )
                        )
                    groups.append(group)
                for row in zip_longest(*groups, fillvalue=None):
                    for item in cast(tuple[Resource | None, ...], row):
                        if item is None:
                            continue
                        found.append(item)
                        if query.limit is not None and len(found) == query.limit:
                            return finish()
                if query.limit is None:
                    incomplete = incomplete or any(active)
                    break
        if not received:
            diagnostics.append(empty_response(self.adapter_type))
        if incomplete:
            diagnostics.append(first_page_only(self.adapter_type))
        return finish()

    def _search_stages(
        self,
        endpoint: str,
        query: SearchQuery,
        queries: list[str],
        terms: tuple[str, ...],
    ) -> Iterator[tuple[_SearchStage, JsonObject | None]]:
        """Use one complete regional response for a bounded single-term supplement.

        The primary queries and the unbounded first-page contract are unchanged.
        A partial compact response cannot establish regional priority globally;
        retain the existing staged paging in that case.
        """
        for index, text in enumerate(queries):
            if query.area is None:
                yield (({"q": text}, frozenset({0})),), None
                continue
            stages = _area_searches(query.area, text)
            if index == 1 and query.limit is not None and len(terms) == 1:
                params = {"q": _compact_area_query(text, stages)}
                response: JsonObject
                try:
                    response = self._object(
                        self._ckan.action(
                            endpoint,
                            "package_search",
                            {**params, "rows": 100, "start": 0},
                        ),
                        "G Spatial compact search result",
                    )
                except (ProviderMetadataError, ProviderResponseError):
                    # The optional optimized query may be unsupported. Only
                    # successful original searches may recover from this error.
                    response = cast(JsonObject, {})
                count = cast(object, response.get("count"))
                raw = cast(object, response.get("results"))
                if (
                    type(count) is int
                    and isinstance(raw, list)
                    and count == len(cast(list[Any], raw))
                    and all(isinstance(item, Mapping) for item in cast(list[Any], raw))
                ):
                    packages = cast(list[JsonObject], raw)
                    for stage in stages:
                        priorities = frozenset(value for _, p in stage for value in p)
                        selected = [
                            p
                            for p in packages
                            if _area_priority(p, query.area) in priorities
                        ]
                        # This is an in-memory partition, not another API query.
                        # Provenance retains the actual compact request.
                        yield (
                            ((params, priorities),),
                            {
                                "count": len(selected),
                                "results": selected,
                            },
                        )
                    continue
            for stage in stages:
                yield stage, None
