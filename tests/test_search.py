import pytest

from rhinestone.errors import (
    CredentialUnavailableError,
    ProviderMetadataError,
    ProviderResponseError,
)
from rhinestone.models import ProviderSearchResults, SearchDiagnostic, SearchQuery
from rhinestone.search import SearchCoordinator


class SearchableAdapter:
    source_id = "searchable"
    searchable = True
    search_conditions = frozenset({"text", "limit"})
    required_search_conditions: frozenset[str] = frozenset()
    area_text_fallback = False

    def __init__(self) -> None:
        self.queries: list[SearchQuery] = []

    def search(self, query: SearchQuery) -> tuple[object, ...]:
        self.queries.append(query)
        return (object(),)


class ResolveOnlyAdapter:
    source_id = "resolve-only"

    def __init__(self) -> None:
        self.called = False

    def resolve(self, config: object) -> object:
        self.called = True
        return object()


class OrderedSearchableAdapter(SearchableAdapter):
    def __init__(self, source_id: str, results: tuple[object, ...]) -> None:
        super().__init__()
        self.source_id = source_id
        self.results = results

    def search(self, query: SearchQuery) -> tuple[object, ...]:
        self.queries.append(query)
        return self.results


class RequiredSearchableAdapter(SearchableAdapter):
    required_search_conditions = frozenset({"text"})


class FailingSearchableAdapter(SearchableAdapter):
    def __init__(self, source_id: str, error: Exception) -> None:
        super().__init__()
        self.source_id = source_id
        self.error = error

    def search(self, query: SearchQuery) -> tuple[object, ...]:
        self.queries.append(query)
        raise self.error


class DiagnosticSearchableAdapter:
    source_id = "searchable"
    searchable = True
    search_conditions = frozenset({"text", "limit"})
    required_search_conditions: frozenset[str] = frozenset()
    area_text_fallback = False

    def __init__(self) -> None:
        self.queries: list[SearchQuery] = []

    def search(self, query: SearchQuery) -> ProviderSearchResults:
        self.queries.append(query)
        return ProviderSearchResults(
            (),
            (
                SearchDiagnostic(
                    source_id=self.source_id,
                    skipped_conditions=frozenset(),
                    reason="item_skipped",
                    resource_identifier="item-1",
                    detail="missing_data_asset",
                ),
            ),
        )


def test_search_calls_only_adapters_declaring_search_capability() -> None:
    """検索不能な Provider Adapter を federated search が誤って呼ばないために必要である。"""
    searchable = SearchableAdapter()
    resolve_only = ResolveOnlyAdapter()
    coordinator = SearchCoordinator((resolve_only, searchable))
    query = SearchQuery(text="river", limit=5)

    grouped = coordinator.search(query)

    assert searchable.queries == [query]
    assert resolve_only.called is False
    assert tuple(grouped.keys()) == ("searchable",)


def test_unsupported_search_condition_is_reported_and_projected() -> None:
    """非対応条件を診断可能にし、対応条件だけをproviderへ渡すために必要である。"""
    searchable = SearchableAdapter()
    coordinator = SearchCoordinator((searchable,))
    query = SearchQuery(
        text="river", bbox=(139.0, 35.0, 140.0, 36.0), providers=["searchable"]
    )

    results = coordinator.search(query)

    assert results.diagnostics[0].source_id == "searchable"
    assert results.diagnostics[0].skipped_conditions == frozenset({"bbox"})
    assert searchable.queries == [SearchQuery(text="river")]


def test_missing_required_search_condition_skips_provider_and_reports_reason() -> None:
    searchable = RequiredSearchableAdapter()
    coordinator = SearchCoordinator((searchable,))

    results = coordinator.search(SearchQuery(bbox=(139.0, 35.0, 140.0, 36.0), limit=5))

    assert results.keys() == ()
    assert results.diagnostics[0].source_id == "searchable"
    assert results.diagnostics[0].skipped_conditions == frozenset({"bbox"})
    assert results.diagnostics[0].reason == "missing_required"
    assert results.diagnostics[0].missing_conditions == frozenset({"text"})
    assert searchable.queries == []


def test_results_remain_grouped_by_provider() -> None:
    """比較不能な provider 固有 ranking score を一つの順位へ混ぜないために必要である。"""
    first = SearchableAdapter()
    first.source_id = "stac"
    second = SearchableAdapter()
    second.source_id = "ckan"

    grouped = SearchCoordinator((first, second)).search(SearchQuery(text="river"))

    assert tuple(grouped.keys()) == ("stac", "ckan")
    assert len(grouped["ckan"]) == 1
    assert len(grouped["stac"]) == 1


def test_federated_sequence_uses_configuration_order_not_source_id_order() -> None:
    """Provider名の辞書順を横断rankingの代理にしないために必要である。"""
    first_results = (object(), object())
    second_results = (object(), object())
    first = OrderedSearchableAdapter("z-provider", first_results)
    second = OrderedSearchableAdapter("a-provider", second_results)

    results = SearchCoordinator((first, second)).search(SearchQuery(text="river"))

    assert results.keys() == ("z-provider", "a-provider")
    assert tuple(results) == first_results + second_results
    assert results[0] is first_results[0]
    assert results["z-provider"] == first_results
    assert results["a-provider"] == second_results


def test_single_provider_sequence_preserves_provider_order() -> None:
    """単一Providerで従来のindexing UXとprovider内順序を維持するために必要である。"""
    provider_results = (object(), object())
    provider = OrderedSearchableAdapter("provider", provider_results)

    results = SearchCoordinator((provider,)).search(SearchQuery(text="river"))

    assert tuple(results) == provider_results
    assert results[0] is provider_results[0]


def test_search_executions_report_provider_timing_and_result_count() -> None:
    provider = OrderedSearchableAdapter("provider", (object(), object()))

    results = SearchCoordinator((provider,)).search(SearchQuery(text="river"))

    assert len(results.executions) == 1
    execution = results.executions[0]
    assert execution.source_id == "provider"
    assert execution.result_count == 2
    assert execution.elapsed_ms >= 0


def test_expected_provider_failure_isolated_from_other_sources() -> None:
    failing = FailingSearchableAdapter("unavailable", ProviderMetadataError("secret"))
    healthy = OrderedSearchableAdapter("healthy", (object(),))

    results = SearchCoordinator((failing, healthy)).search(SearchQuery(text="river"))

    assert len(results) == 1
    assert results.keys() == ("healthy",)
    assert results.diagnostics[0].source_id == "unavailable"
    assert results.diagnostics[0].reason == "provider_failure"
    assert results.diagnostics[0].failure_type == "metadata"
    assert [(item.source_id, item.result_count) for item in results.executions] == [
        ("unavailable", 0),
        ("healthy", 1),
    ]


def test_all_expected_provider_failures_return_empty_results_and_diagnostics() -> None:
    metadata = FailingSearchableAdapter("metadata", ProviderMetadataError("hidden"))
    response = FailingSearchableAdapter("response", ProviderResponseError("hidden"))
    credential = FailingSearchableAdapter(
        "credential", CredentialUnavailableError("hidden")
    )

    results = SearchCoordinator((metadata, response, credential)).search(
        SearchQuery(text="river")
    )

    assert len(results) == 0
    assert [diagnostic.source_id for diagnostic in results.diagnostics] == [
        "metadata",
        "response",
        "credential",
    ]
    assert [diagnostic.failure_type for diagnostic in results.diagnostics] == [
        "metadata",
        "response",
        "credential",
    ]


def test_provider_failure_is_distinct_from_a_successful_empty_provider() -> None:
    failing = FailingSearchableAdapter("unavailable", ProviderResponseError("hidden"))
    empty = OrderedSearchableAdapter("empty", ())

    results = SearchCoordinator((failing, empty)).search(SearchQuery(text="river"))

    assert results.keys() == ("empty",)
    assert results["empty"] == ()
    assert results.diagnostics[0].reason == "provider_failure"
    assert results.diagnostics[0].failure_type == "response"


def test_provider_item_diagnostics_are_preserved() -> None:
    results = SearchCoordinator((DiagnosticSearchableAdapter(),)).search(SearchQuery())

    assert results.keys() == ("searchable",)
    assert results.diagnostics[0].resource_identifier == "item-1"
    assert results.diagnostics[0].detail == "missing_data_asset"


def test_unexpected_provider_errors_are_not_swallowed() -> None:
    failing = FailingSearchableAdapter("broken", TypeError("bug"))

    with pytest.raises(TypeError, match="bug"):
        SearchCoordinator((failing,)).search(SearchQuery(text="river"))
