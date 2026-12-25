"""Federated search over capable provider adapters."""

from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from time import perf_counter
from typing import overload

from ._adapter_contracts import (
    SearchableRegisteredProviderAdapter,
    SearchParticipant,
    is_searchable_provider,
)
from ._search_diagnostics import format_exclusions, is_unverified_format
from .adapters.knowledge import AreaKnowledgeAdapter
from .adapters.knowledge.models import AdministrativeArea
from .errors import (
    ConfigValidationError,
    CredentialUnavailableError,
    KnowledgeResolutionError,
    KnowledgeValidationError,
    ProviderMetadataError,
    ProviderResponseError,
)
from .models import (
    ProviderSearchResults,
    Resource,
    SearchDiagnostic,
    SearchExecution,
    SearchQuery,
)
from .representations import Format, FormatPreset, canonical_format

# Ignoring one of these returns candidates unrelated to what was asked for.
_ESSENTIAL_CONDITIONS = frozenset({"area", "bbox", "text"})


def _result_formats(result: Resource) -> frozenset[Format]:
    """Return formats declared for the selected resource only."""
    found: set[Format] = set()
    for value in result.formats:
        normalized = canonical_format(value)
        try:
            found.add(Format(normalized))
        except ValueError:
            pass
    return frozenset(found)


def _matches_format(result: Resource, query: SearchQuery) -> bool:
    requested = query.expanded_formats
    available = _result_formats(result)
    if available & requested:
        return True
    return not available and Format.UNKNOWN in requested


class SearchResults(Sequence[Resource]):
    """Provider-grouped results with deterministic sequence traversal.

    Integer indexing and iteration concatenate groups in their supplied order and
    preserve each provider's result order. The concatenated sequence is not a
    relevance ranking across providers; use source-grouped access when provider
    ranking semantics matter.
    """

    def __init__(
        self,
        grouped: Mapping[str, tuple[Resource, ...]],
        diagnostics: Iterable[SearchDiagnostic] = (),
        executions: Iterable[SearchExecution] = (),
    ) -> None:
        self._results_by_source = OrderedDict(
            (source_id, tuple(results)) for source_id, results in grouped.items()
        )
        self._flattened_results = tuple(
            result for results in self._results_by_source.values() for result in results
        )
        self._diagnostics = tuple(diagnostics)
        self._executions = tuple(executions)

    @classmethod
    def from_grouped(
        cls,
        grouped: Mapping[str, tuple[Resource, ...]],
        diagnostics: Iterable[SearchDiagnostic] = (),
        executions: Iterable[SearchExecution] = (),
    ) -> "SearchResults":
        """Build immutable results from source-grouped Resource tuples."""
        return cls(grouped, diagnostics, executions)

    @property
    def diagnostics(self) -> tuple[SearchDiagnostic, ...]:
        """Return source-scoped diagnostics for the executed search."""
        return self._diagnostics

    @property
    def executions(self) -> tuple[SearchExecution, ...]:
        """Return provider search timings in configured execution order."""

        return self._executions

    @overload
    def __getitem__(self, index: int) -> Resource: ...

    @overload
    def __getitem__(self, index: slice) -> tuple[Resource, ...]: ...

    @overload
    def __getitem__(self, index: str) -> tuple[Resource, ...]: ...

    def __getitem__(self, index: int | slice | str) -> Resource | tuple[Resource, ...]:
        """Return a result, sequence slice, or source-specific result group."""
        if isinstance(index, str):
            return self._results_by_source[index]
        return self._flattened_results[index]

    def __len__(self) -> int:
        """Return the total number of results across all source groups."""
        return len(self._flattened_results)

    def keys(self) -> tuple[str, ...]:
        """Return source IDs in sequence traversal order."""
        return tuple(self._results_by_source)

    def values(self) -> tuple[tuple[Resource, ...], ...]:
        """Return result groups in sequence traversal order."""
        return tuple(self._results_by_source.values())

    def items(self) -> tuple[tuple[str, tuple[Resource, ...]], ...]:
        """Return source IDs and result groups in sequence traversal order."""
        return tuple(self._results_by_source.items())

    def get(
        self, source_id: str, default: tuple[Resource, ...] = ()
    ) -> tuple[Resource, ...]:
        """Get one source group without requiring the source to exist."""
        return self._results_by_source.get(source_id, default)

    def bind(self, binder: Callable[[Resource], Resource]) -> "SearchResults":
        """Bind searched Resources to an application execution context."""
        grouped = OrderedDict(
            (
                source_id,
                tuple(binder(result) for result in results),
            )
            for source_id, results in self._results_by_source.items()
        )
        return SearchResults(grouped, self._diagnostics, self._executions)


class SearchCoordinator:
    """Search capable adapters in configuration order without cross-source ranking."""

    def __init__(
        self,
        adapters: Iterable[SearchParticipant],
        knowledge: AreaKnowledgeAdapter | None = None,
    ) -> None:
        self._adapters = tuple(adapters)
        self._knowledge = knowledge

    def search(self, query: SearchQuery) -> SearchResults:
        """Search, offering CSV when a GIS format search finds nothing.

        Many point locations are published only as CSV. When ``format`` names
        ``FormatPreset.PYOGRIO`` and no source returns a candidate, the same
        conditions are searched once more for CSV. Such results keep
        ``format="csv"`` and their sources report ``format_fallback``.
        """
        found = self._search_sources(query)
        if (
            found
            or not found.executions
            or query.limit == 0
            or FormatPreset.PYOGRIO not in (query.format or ())
            or Format.CSV in query.expanded_formats
            # The caller opted into stopping early on the catalog's format counts.
            or any(d.detail == "no_matching_format_facet" for d in found.diagnostics)
        ):
            return found
        tables = self._search_sources(replace(query, format=(Format.CSV,)))
        if not tables:
            return found
        elapsed = {item.source_id: item.elapsed_ms for item in found.executions}
        return SearchResults.from_grouped(
            dict(tables.items()),
            (
                *tables.diagnostics,
                *(
                    SearchDiagnostic(
                        source_id=source_id,
                        skipped_conditions=frozenset(),
                        reason="format_fallback",
                        detail="csv",
                    )
                    for source_id, results in tables.items()
                    if results
                ),
            ),
            (
                replace(item, elapsed_ms=item.elapsed_ms + elapsed[item.source_id])
                for item in tables.executions
            ),
        )

    def _search_sources(self, query: SearchQuery) -> SearchResults:
        """Search capable adapters and isolate expected provider failures.

        Each source receives only the conditions it declares. Without an explicit
        ``providers`` selection, a source that cannot apply ``text``, ``area``,
        or ``bbox`` is not searched. Unsupported or
        missing required conditions become diagnostics; metadata and response
        failures affect only the failing source. Unexpected programming errors
        continue to propagate.
        """
        selected = None if query.providers is None else set(query.providers)
        if selected is not None:
            unknown = selected - {adapter.source_id for adapter in self._adapters}
            if unknown:
                raise ConfigValidationError(
                    f"Unknown or unconfigured Provider IDs: {sorted(unknown)!r}"
                )
        searchable_adapters = [
            adapter
            for adapter in self._adapters
            if is_searchable_provider(adapter)
            and (selected is None or adapter.source_id in selected)
        ]
        if not searchable_adapters:
            return SearchResults.from_grouped({})
        grouped_results: OrderedDict[str, tuple[Resource, ...]] = OrderedDict()
        diagnostics: list[SearchDiagnostic] = []
        executions: list[SearchExecution] = []
        resolved_area: AdministrativeArea | None = None
        if query.area is not None:
            try:
                if self._knowledge is None:
                    raise KnowledgeResolutionError(
                        "area knowledge adapter is not configured"
                    )
                resolved_area = self._knowledge.resolve_area(query.area)
            except (KnowledgeResolutionError, KnowledgeValidationError):
                return SearchResults.from_grouped(
                    grouped_results,
                    (
                        SearchDiagnostic(
                            source_id=adapter.source_id,
                            skipped_conditions=frozenset({"area"}),
                            reason="area_resolution_failed",
                        )
                        for adapter in searchable_adapters
                    ),
                )

        def search_provider(
            adapter: SearchableRegisteredProviderAdapter,
        ) -> SearchResults:
            return self._search_provider(adapter, query, resolved_area)

        # Workers own their provider state; aggregation follows configuration order.
        with ThreadPoolExecutor(max_workers=4) as executor:
            provider_searches = executor.map(
                search_provider,
                searchable_adapters,
            )
            for results in provider_searches:
                grouped_results.update(results.items())
                diagnostics.extend(results.diagnostics)
                executions.extend(results.executions)
        return SearchResults.from_grouped(grouped_results, diagnostics, executions)

    @staticmethod
    def _search_provider(
        adapter: SearchableRegisteredProviderAdapter,
        query: SearchQuery,
        resolved_area: AdministrativeArea | None,
    ) -> SearchResults:
        """Execute one provider with local diagnostics and timing state."""
        grouped_results: OrderedDict[str, tuple[Resource, ...]] = OrderedDict()
        diagnostics: list[SearchDiagnostic] = []
        executions: list[SearchExecution] = []
        supported_conditions = adapter.search_conditions
        native_format_search = "format" in supported_conditions
        format_conditions: frozenset[str] = (
            frozenset({"format"}) if query.format is not None else frozenset()
        )
        effective_conditions = supported_conditions | format_conditions
        projected_query = query
        area_handled = False
        if resolved_area is not None:
            if "area" in supported_conditions:
                projected_query = replace(query, area=resolved_area.canonical_name)
                area_handled = True
            elif "bbox" in supported_conditions:
                projected_query = replace(
                    query,
                    area=None,
                    bbox=resolved_area.bbox.as_tuple(),
                )
                area_handled = True
            elif "text" in supported_conditions and adapter.area_text_fallback:
                text = resolved_area.canonical_name
                if query.text:
                    text = f"{query.text} {text}"
                projected_query = replace(query, area=None, text=text)
                area_handled = True
            else:
                projected_query = replace(query, area=None)

        unsupported_conditions = query.supplied_conditions - effective_conditions
        if area_handled:
            unsupported_conditions -= {"area"}
        required_conditions = adapter.required_search_conditions
        missing_required_conditions = (
            required_conditions - projected_query.supplied_conditions
        )
        # Naming a Provider opts in to its results despite ignored conditions.
        excluded_by_default = query.providers is None and bool(
            unsupported_conditions & _ESSENTIAL_CONDITIONS
        )
        if unsupported_conditions or missing_required_conditions:
            diagnostics.append(
                SearchDiagnostic(
                    source_id=adapter.source_id,
                    skipped_conditions=unsupported_conditions,
                    reason=(
                        "missing_required"
                        if missing_required_conditions
                        else "unsupported"
                    ),
                    missing_conditions=missing_required_conditions,
                    detail="not_searched" if excluded_by_default else None,
                )
            )
        if missing_required_conditions or excluded_by_default:
            return SearchResults.from_grouped(grouped_results, diagnostics)
        if (
            query.supplied_conditions
            and not projected_query.supplied_conditions & effective_conditions
        ):
            return SearchResults.from_grouped(grouped_results, diagnostics)
        started = perf_counter()
        provider_results: tuple[Resource, ...] = ()
        try:
            adapter_query = projected_query.project(supported_conditions)
            if query.format is not None and not native_format_search:
                adapter_query = replace(adapter_query, limit=None)
            adapter_results = adapter.search(adapter_query)
            provider_results = tuple(adapter_results)
            if isinstance(adapter_results, ProviderSearchResults):
                diagnostics.extend(adapter_results.diagnostics)
            if query.format is not None and not native_format_search:
                excluded = {
                    index: is_unverified_format(result.formats)
                    for index, result in enumerate(provider_results)
                    if not _matches_format(result, query)
                }
                diagnostics.extend(
                    format_exclusions(adapter.source_id, excluded.values())
                )
                provider_results = tuple(
                    result
                    for index, result in enumerate(provider_results)
                    if index not in excluded
                )
                if query.limit is not None:
                    provider_results = provider_results[: query.limit]
            grouped_results[adapter.source_id] = provider_results
        except ProviderMetadataError:
            diagnostics.append(
                SearchDiagnostic(
                    source_id=adapter.source_id,
                    skipped_conditions=frozenset(),
                    reason="provider_failure",
                    failure_type="metadata",
                )
            )
        except ProviderResponseError:
            diagnostics.append(
                SearchDiagnostic(
                    source_id=adapter.source_id,
                    skipped_conditions=frozenset(),
                    reason="provider_failure",
                    failure_type="response",
                )
            )
        except CredentialUnavailableError:
            diagnostics.append(
                SearchDiagnostic(
                    source_id=adapter.source_id,
                    skipped_conditions=frozenset(),
                    reason="provider_failure",
                    failure_type="credential",
                )
            )
        finally:
            executions.append(
                SearchExecution(
                    source_id=adapter.source_id,
                    elapsed_ms=(perf_counter() - started) * 1000,
                    result_count=len(provider_results),
                )
            )
        return SearchResults.from_grouped(grouped_results, diagnostics, executions)
