"""Diagnostics that explain why a search returned fewer deliveries."""

from collections.abc import Collection, Iterable

from .models import SearchDiagnostic

# A container or a landing page does not say which format it delivers.
_UNVERIFIED_FORMATS = frozenset({"url", "zip"})


def is_unverified_format(formats: Iterable[str]) -> bool:
    """Whether declared formats cannot rule the requested format out."""
    declared = frozenset(formats)
    return not declared or bool(declared & _UNVERIFIED_FORMATS)


def format_exclusions(
    source_id: str, excluded: Collection[bool]
) -> list[SearchDiagnostic]:
    """Count excluded deliveries, each flagged as unverified or not."""
    unverified = sum(excluded)
    return [
        SearchDiagnostic(
            source_id=source_id,
            skipped_conditions=frozenset(),
            reason="format_excluded",
            detail=detail,
            excluded_count=count,
        )
        for detail, count in (
            ("format_mismatch", len(excluded) - unverified),
            ("unverified_format", unverified),
        )
        if count
    ]


def empty_response(source_id: str) -> SearchDiagnostic:
    """The provider answered successfully with no datasets."""
    return SearchDiagnostic(
        source_id=source_id, skipped_conditions=frozenset(), reason="empty_response"
    )


def first_page_only(source_id: str) -> SearchDiagnostic:
    """An unlimited search stopped although the provider reports more datasets."""
    return SearchDiagnostic(
        source_id=source_id,
        skipped_conditions=frozenset(),
        reason="partial_search",
        detail="first_page_only",
    )
