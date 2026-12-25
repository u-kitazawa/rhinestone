"""Discovery adapter for the Japanese cross-CKAN search service."""

from collections import Counter, deque
from collections.abc import Iterator, Mapping
from typing import Any, cast

from ...._search_diagnostics import (
    empty_response,
    first_page_only,
    format_exclusions,
    is_unverified_format,
)
from ...._uri import is_valid_http_authority
from ....errors import (
    ConfigValidationError,
    ProviderResponseError,
    UnsupportedProviderError,
)
from ....models import (
    DiscoveryRecord,
    Metadata,
    Provenance,
    ProviderSearchResults,
    Reference,
    Resource,
    SearchDiagnostic,
    SearchQuery,
)
from ....representations import canonical_format
from ....resolution import resource_from_delivery
from ....security import DestinationPolicy
from ...knowledge._japan_administrative_areas import JAPAN_ADMINISTRATIVE_AREAS
from .._ckan_resources import (
    declared_license,
    filtered_resource_package,
    package_objects,
    resource_objects,
)
from ..base import JsonObject, JsonTransport, ProviderAdapter
from .parsing import optional_string, organization_title, resource_format

DEFAULT_ENDPOINT = "https://search.ckan.jp/backend/api"


class SearchCkanJpAdapter(ProviderAdapter):
    """Discover executable direct resources from search.ckan.jp metadata."""

    adapter_type = "search-ckan-jp"
    search_conditions = frozenset({"text", "format", "limit"})
    required_search_conditions = frozenset({"text"})

    def __init__(
        self,
        get_json: JsonTransport,
        endpoint: str | None = DEFAULT_ENDPOINT,
        destination_policy: DestinationPolicy | None = None,
    ) -> None:
        super().__init__(
            get_json=get_json,
            endpoint=endpoint,
            destination_policy=destination_policy,
        )

    def load(self, reference: Reference) -> Resource:
        """Reject direct loading because this adapter is discovery-only."""
        raise UnsupportedProviderError(
            "search-ckan-jp is a discovery-only source and cannot resolve resources"
        )

    def search(
        self, query: SearchQuery
    ) -> tuple[Resource, ...] | ProviderSearchResults:
        """Search the official search.ckan.jp endpoint using text criteria."""
        if query.text is None:
            raise ConfigValidationError(
                "search-ckan-jp requires a text condition for discovery"
            )
        if query.limit == 0:
            return ()
        endpoint = self._endpoint_from({}, DEFAULT_ENDPOINT)
        terms = _search_terms(query.text)
        resource_terms = tuple(term for term in terms if term not in _AREA_NAMES)
        params: dict[str, Any] = {"q": _text_query(terms)}
        if query.limit is not None:
            params["rows"] = min(100, max(10, query.limit))
        found: list[Resource] = []
        diagnostics: list[SearchDiagnostic] = []
        excluded: dict[object, bool] = {}

        def finish() -> tuple[Resource, ...] | ProviderSearchResults:
            return self._search_results(
                found,
                [
                    *diagnostics,
                    *format_exclusions(self.adapter_type, excluded.values()),
                ],
            )

        seen: set[tuple[str | None, str | None, str | None, str | None, str | None]] = (
            set()
        )
        for packages, page_params in self._pages(
            endpoint, params, diagnostics, query, found
        ):
            batches: list[deque[Resource]] = []
            for package in packages:
                if package is None:
                    continue
                items: deque[Resource] = deque()
                for item in self._package_results(
                    package, endpoint, page_params, diagnostics, query, excluded
                ):
                    identity = (
                        optional_string(package.get("xckan_id"))
                        or optional_string(package.get("id")),
                        optional_string(package.get("xckan_site_url")),
                        item.provenance.dataset_identifier,
                        item.provenance.resource_identifier,
                        item.uri,
                    )
                    if identity in seen:
                        continue
                    seen.add(identity)
                    items.append(item)
                if items:
                    batches.append(
                        deque(
                            sorted(
                                items,
                                key=lambda item: _resource_priority(
                                    item, resource_terms
                                ),
                            )
                        )
                    )
            # Keep native Dataset relevance while giving each Dataset a turn.
            while batches:
                remaining: list[deque[Resource]] = []
                for items in batches:
                    found.append(items.popleft())
                    if query.limit is not None and len(found) == query.limit:
                        return finish()
                    if items:
                        remaining.append(items)
                batches = remaining
        return finish()

    def _pages(
        self,
        endpoint: str,
        params: dict[str, Any],
        diagnostics: list[SearchDiagnostic],
        query: SearchQuery,
        found: list[Resource],
    ) -> Iterator[tuple[tuple[JsonObject | None, ...], dict[str, Any]]]:
        # Fetch more datasets on subsequent requests without changing the
        # round-robin groups or inspecting unused groups after reaching limit.
        group_size: int | None = params.get("rows")
        start = 0
        while True:
            page_params = dict(params)
            if start:
                page_params["start"] = start
            response = self._request(f"{endpoint}/package_search", page_params)
            if response.get("success") is not True:
                raise ProviderResponseError("search.ckan.jp search was not successful")
            result = self._object(response.get("result"), "search.ckan.jp result")
            raw = result.get("results")
            if group_size is None or not isinstance(raw, list):
                packages = package_objects(raw, self.adapter_type, diagnostics)
                yield packages, page_params
                received = len(packages)
            else:
                entries = cast(list[Any], raw)
                received = len(entries)
                for offset in range(0, received, group_size):
                    group = entries[offset : offset + group_size]
                    yield (
                        package_objects(group, self.adapter_type, diagnostics),
                        page_params,
                    )
            if start == 0 and not received and result.get("count", 0) == 0:
                diagnostics.append(empty_response(self.adapter_type))
            if group_size is None:
                total = result.get("count")
                if type(total) is int and total > received:
                    diagnostics.append(first_page_only(self.adapter_type))
                return
            total = result.get("count")
            if type(total) is not int or total < 0:
                raise ProviderResponseError(
                    "search.ckan.jp result count must be an integer"
                )
            if start + received >= total:
                return
            if not received:
                raise ProviderResponseError(
                    "search.ckan.jp result is empty before its declared count"
                )
            if (
                start == 0
                and not found
                and query.use_format_facets
                and query.format is not None
                and _formats_absent(result, query)
            ):
                diagnostics.append(
                    SearchDiagnostic(
                        source_id=self.adapter_type,
                        skipped_conditions=frozenset(),
                        reason="partial_search",
                        detail="no_matching_format_facet",
                    )
                )
                return
            start += received
            remaining = total - start
            batch_size = (100 // group_size) * group_size
            params = {**params, "rows": max(group_size, min(batch_size, remaining))}

    def _package_results(
        self,
        package: JsonObject,
        endpoint: str,
        params: dict[str, Any],
        diagnostics: list[SearchDiagnostic] | None = None,
        query: SearchQuery | None = None,
        excluded: dict[object, bool] | None = None,
    ) -> tuple[Resource, ...]:
        diagnostics = [] if diagnostics is None else diagnostics
        excluded = {} if excluded is None else excluded
        package_id = optional_string(package.get("xckan_original_id"))
        if package_id is None:
            package_id = optional_string(package.get("id"))
        title = (
            optional_string(package.get("xckan_title"))
            or optional_string(package.get("title"))
            or package_id
        )
        if title is None:
            return ()
        description = optional_string(package.get("notes"))
        publisher = organization_title(package.get("organization"))
        license_name = declared_license(package)
        site_url = optional_string(package.get("xckan_site_url"))
        resources = resource_objects(
            package.get("resources"), self.adapter_type, diagnostics
        )
        invalid_urls = {
            index
            for index, resource in enumerate(resources)
            if (
                (uri := optional_string(resource.get("url"))) is not None
                and (not uri or not is_valid_http_authority(uri))
            )
        }
        safe_package = filtered_resource_package(package, resources)
        if invalid_urls:
            safe_package = {
                **package,
                "resources": [
                    (
                        {**resource, "url": "[redacted]"}
                        if index in invalid_urls
                        else resource
                    )
                    for index, resource in enumerate(resources)
                ],
            }
        found: list[Resource] = []
        for index, resource in enumerate(resources):
            resource_id = optional_string(resource.get("id"))
            uri = optional_string(resource.get("url"))
            format_name = resource_format(resource)
            if resource_id is None or uri is None or format_name is None:
                continue
            if index in invalid_urls:
                diagnostics.append(
                    SearchDiagnostic(
                        source_id=self.adapter_type,
                        skipped_conditions=frozenset(),
                        reason="item_skipped",
                        resource_identifier=resource_id,
                        detail="invalid_resource_url",
                    )
                )
                continue
            # Building immutable metadata copies the full catalog record for
            # each delivery. Only do that for matching formats, after diagnostics.
            if (
                query is not None
                and query.format is not None
                and not self._matches_query_formats(frozenset({format_name}), query)
            ):
                excluded[(package_id, resource_id, uri)] = is_unverified_format(
                    {format_name}
                )
                continue
            metadata = Metadata(
                title=title,
                description=description,
                publisher=publisher,
                license=license_name,
                raw=safe_package,
            )
            provenance = Provenance(
                provider=optional_string(package.get("xckan_site_name"))
                or "search-ckan-jp",
                dataset_identifier=package_id,
                resource_identifier=resource_id,
                api_endpoint=endpoint,
                original_url=site_url or uri,
                query_parameters=params,
                adapter=self.adapter_type,
                raw={"catalog": safe_package, "resource": resource},
            )
            target_parameters: dict[str, Any] = {
                "uri": uri,
                "format": format_name,
                "metadata": {
                    "title": title,
                    "description": description,
                    "publisher": publisher,
                    "license": license_name,
                    "raw": safe_package,
                },
            }
            media_type = optional_string(resource.get("mimetype"))
            if media_type is not None and not media_type.strip():
                media_type = None
            if media_type is not None:
                target_parameters["media_type"] = media_type
            target_metadata = Metadata(
                title=title,
                description=description,
                publisher=publisher,
                license=license_name,
                raw=safe_package,
            )
            target_provenance = Provenance(
                provider="direct",
                dataset_identifier=package_id,
                resource_identifier=resource_id,
                original_url=uri,
                adapter="direct",
                raw={"catalog": safe_package, "resource": resource},
            )
            found.append(
                resource_from_delivery(
                    reference=Reference(
                        "direct",
                        dataset_identifier=package_id,
                        resource_identifier=resource_id,
                        parameters=target_parameters,
                    ),
                    uri=uri,
                    format=format_name,
                    media_type=media_type,
                    metadata=target_metadata,
                    provenance=target_provenance,
                    discovery=DiscoveryRecord(
                        source_id=self.adapter_type,
                        metadata=metadata,
                        provenance=provenance,
                        raw_metadata={"catalog": safe_package, "resource": resource},
                    ),
                )
            )
        return tuple(found)

    @staticmethod
    def _search_results(
        found: list[Resource], diagnostics: list[SearchDiagnostic]
    ) -> tuple[Resource, ...] | ProviderSearchResults:
        results = tuple(found)
        if diagnostics:
            return ProviderSearchResults(results, tuple(diagnostics))
        return results

    @staticmethod
    def _matches_query_formats(formats: frozenset[str], query: SearchQuery) -> bool:
        requested = {value.value for value in query.expanded_formats}
        return bool(formats & requested) or (not formats and "unknown" in requested)


def _formats_absent(result: JsonObject, query: SearchQuery) -> bool:
    """Use only valid nonempty Solr field counts as a hint, never proof."""
    facets = result.get("facets")
    if not isinstance(facets, Mapping):
        return False
    fields = cast(JsonObject, facets).get("facet_fields")
    if not isinstance(fields, Mapping):
        return False
    raw = cast(JsonObject, fields).get("res_format")
    if not isinstance(raw, list):
        return False
    values = cast(list[Any], raw)
    if not values or len(values) % 2:
        return False
    requested = {item.value for item in query.expanded_formats}
    for name, count in zip(values[::2], values[1::2], strict=True):
        fmt = canonical_format(name)
        if fmt is None or type(count) is not int or count <= 0 or fmt in requested:
            return False
    return True


_PREFECTURES = tuple(
    area.canonical_name for area in JAPAN_ADMINISTRATIVE_AREAS if len(area.code) == 2
)
# A globally unique snapshot alias avoids requiring an omitted prefecture name.
# Ambiguous municipality names retain both prefecture and municipality criteria.
_ALIAS_COUNTS = Counter(
    alias for area in JAPAN_ADMINISTRATIVE_AREAS for alias in area.aliases
)
_AREA_TERMS = {
    area.canonical_name: (
        (min(aliases, key=len),)
        if (
            aliases := tuple(
                alias for alias in area.aliases if _ALIAS_COUNTS[alias] == 1
            )
        )
        else (prefecture, area.canonical_name[len(prefecture) :])
    )
    for area in JAPAN_ADMINISTRATIVE_AREAS
    for prefecture in _PREFECTURES
    if len(area.code) > 2 and area.canonical_name.startswith(prefecture)
}

_AREA_NAMES = {
    name
    for area in JAPAN_ADMINISTRATIVE_AREAS
    for name in (area.canonical_name, *area.aliases)
}


def _search_terms(text: str) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            part for term in text.split() for part in _AREA_TERMS.get(term, (term,))
        )
    )


def _text_query(terms: tuple[str, ...]) -> str:
    """Use the service's guaranteed title field and Standard Query Parser."""
    clauses: list[str] = []
    for term in terms:
        # Quotes preserve each user word as a phrase; escape query syntax so
        # user input cannot introduce fields, operators, boosts or wildcards.
        escaped = "".join(
            "\\" + char if char in '+-&|!(){}[]^"~*?:\\/' else char for char in term
        )
        phrase = f'"{escaped}"'
        clauses.append(
            f"(xckan_title:{phrase}^8 OR xckan_title:*{escaped}*^4 OR {phrase})"
        )
    return " AND ".join(clauses)


def _resource_priority(item: Resource, terms: tuple[str, ...]) -> tuple[int, int]:
    """Prefer declared Resource names matching the query inside each Dataset."""
    assert item.discovery is not None
    resource = item.discovery.raw_metadata["resource"]
    name = (optional_string(resource.get("name")) or "").casefold()
    description = (optional_string(resource.get("description")) or "").casefold()
    return (
        -sum(term.casefold() in name for term in terms),
        -sum(term.casefold() in description for term in terms),
    )
