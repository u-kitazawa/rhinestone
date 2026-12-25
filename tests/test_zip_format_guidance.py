"""Guide callers from a container format to an openable declaration."""

from types import SimpleNamespace
from typing import Any

import pytest

from rhinestone import Reference, configure
from rhinestone.errors import RuntimeAdapterUnavailableError

_URI = "https://example.org/boundary.zip"


def resource(**parameters: str) -> Any:
    return configure().load(Reference("direct", parameters={"uri": _URI, **parameters}))


@pytest.mark.parametrize("library", ["pyogrio", "gdal"])
def test_container_format_error_shows_a_valid_declaration(library: str) -> None:
    with pytest.raises(RuntimeAdapterUnavailableError) as error:
        configure().open(resource(format="zip"), library, runtime=object())

    assert "'format': 'shapefile', 'archive': 'zip'" in str(error.value)


def test_suggested_declaration_reaches_pyogrio() -> None:
    opened: list[str] = []
    runtime = SimpleNamespace(read_dataframe=opened.append)

    configure().open(
        resource(format="shapefile", archive="zip"), "pyogrio", runtime=runtime
    )

    assert opened == ["/vsizip//vsicurl/" + _URI]


def test_other_incompatibility_has_no_container_hint() -> None:
    with pytest.raises(RuntimeAdapterUnavailableError) as error:
        configure().open(resource(format="geotiff"), "pyogrio", runtime=object())

    assert "archive" not in str(error.value)
