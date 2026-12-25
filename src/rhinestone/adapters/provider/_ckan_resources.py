"""Validate CKAN search distributions without losing valid sibling resources."""

from collections.abc import Mapping
from typing import Any, cast

from ...errors import ProviderResponseError
from ...models import SearchDiagnostic
from .base import JsonObject


def resource_objects(
    value: Any, source_id: str, diagnostics: list[SearchDiagnostic]
) -> tuple[JsonObject, ...]:
    """Reject broken containers and diagnose individual non-object members."""
    if isinstance(value, Mapping):
        return (cast(JsonObject, value),)
    if not isinstance(value, list):
        raise ProviderResponseError("CKAN resources must be an object or array")
    found: list[JsonObject] = []
    for item in cast(list[Any], value):
        if isinstance(item, Mapping):
            found.append(cast(JsonObject, item))
        else:
            diagnostics.append(
                SearchDiagnostic(
                    source_id=source_id,
                    skipped_conditions=frozenset(),
                    reason="item_skipped",
                    detail="invalid_resource",
                )
            )
    return tuple(found)


def package_objects(
    value: Any, source_id: str, diagnostics: list[SearchDiagnostic]
) -> tuple[JsonObject | None, ...]:
    """Keep invalid slots so pagination counts all received packages."""
    if isinstance(value, Mapping):
        return (cast(JsonObject, value),)
    if not isinstance(value, list):
        raise ProviderResponseError("CKAN packages must be an object or array")
    found: list[JsonObject | None] = []
    for item in cast(list[Any], value):
        if isinstance(item, Mapping):
            found.append(cast(JsonObject, item))
        else:
            found.append(None)
            diagnostics.append(
                SearchDiagnostic(
                    source_id=source_id,
                    skipped_conditions=frozenset(),
                    reason="item_skipped",
                    detail="invalid_dataset",
                )
            )
    return tuple(found)


def filtered_resource_package(
    package: JsonObject, resources: tuple[JsonObject, ...]
) -> JsonObject:
    """Remove quarantined members from the raw metadata of valid siblings."""
    original = package.get("resources")
    if isinstance(original, list) and len(cast(list[Any], original)) != len(resources):
        return {**package, "resources": list(resources)}
    return package


def declared_license(package: JsonObject) -> str | None:
    """Return the license name the dataset declares, else its identifier.

    Custom names are kept verbatim. CKAN's ``notspecified`` placeholder and
    blank values are not licenses, so nothing is inferred from them.
    """
    for key in ("license_title", "license_id"):
        value = package.get(key)
        if isinstance(value, str) and value.strip():
            if key == "license_id" and value == "notspecified":
                return None
            return value
    return None
