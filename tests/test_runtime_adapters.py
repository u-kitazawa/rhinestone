from dataclasses import replace
from typing import Any, cast

import pytest

from rhinestone.adapters.runtime import (
    GdalAdapter,
    JsonServiceAdapter,
    PyogrioAdapter,
    RasterioAdapter,
    RuntimeAdapter,
)
from rhinestone.errors import ResourceAccessError
from rhinestone.models import (
    AccessPlan,
    Metadata,
    Provenance,
    Reference,
    Resource,
)
from rhinestone.security import DestinationPolicy


def make_resource(
    uri: str,
    format_name: str,
    attributes: dict[str, Any] | None = None,
    remote: bool = False,
) -> Resource:
    metadata = Metadata(title="Data", raw={})
    provenance = Provenance(provider="direct", raw={})
    plan = (
        AccessPlan(
            kind="remote-dataset",
            uri=uri,
            format=format_name,
            media_type="application/octet-stream",
        )
        if remote
        else AccessPlan(
            kind="file",
            uri=uri,
            format=format_name,
            media_type="application/octet-stream",
            options={
                key: value
                for key, value in (attributes or {}).items()
                if key in {"archive", "encoding"}
            },
        )
    )
    return Resource(
        uri=uri,
        format=format_name,
        media_type="application/octet-stream",
        metadata=metadata,
        provenance=provenance,
        access_plan=plan,
        reference=Reference("direct", resource_identifier=uri),
    )


class BasicRuntimeAdapter(RuntimeAdapter):
    name = "basic"
    priority = 0

    def supports(self, plan: AccessPlan) -> bool:
        return True

    def open(
        self,
        plan: AccessPlan,
        runtime: Any,
        *,
        destination_policy: DestinationPolicy | None = None,
    ) -> Any:
        return runtime


class FakeGdal:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def OpenEx(
        self,
        uri: str,
        open_options: tuple[str, ...] = (),
    ) -> object:
        self.calls.append((uri, open_options))
        return {"runtime": "gdal", "uri": uri}


def test_gdal_translates_remote_zip_and_encoding_without_selecting_resource() -> None:
    """選択済みZIP ShapefileをGDAL URI/optionsへ翻訳し、別Resourceを選ばないために必要である。"""
    resource = make_resource(
        "https://files.example/rivers.zip",
        "shapefile",
        {"archive": "zip", "encoding": "cp932"},
    )
    runtime = FakeGdal()

    assert resource.access_plan is not None
    data = GdalAdapter().open(resource.access_plan, runtime)

    assert runtime.calls == [
        (
            "/vsizip//vsicurl/https://files.example/rivers.zip",
            ("ENCODING=CP932",),
        )
    ]
    assert data["runtime"] == "gdal"
    assert resource.access_plan is not None
    assert GdalAdapter().supports(resource.access_plan) is True


def test_gdal_translates_uppercase_https_remote_zip() -> None:
    resource = make_resource(
        "HTTPS://files.example/rivers.zip", "shapefile", {"archive": "zip"}
    )
    runtime = FakeGdal()

    assert resource.access_plan is not None
    GdalAdapter().open(resource.access_plan, runtime)

    assert runtime.calls == [("/vsizip//vsicurl/HTTPS://files.example/rivers.zip", ())]


def test_gdal_exposes_tile_xml_translation() -> None:
    xml = GdalAdapter.tile_xml(
        {"url": "https://tiles.example/{z}/{x}/{y}.png", "min_zoom": 2, "max_zoom": 5}
    )

    assert "https://tiles.example/${z}/${x}/${y}.png" in xml


@pytest.mark.parametrize("tile", ([], {"url": 1}))
def test_gdal_rejects_invalid_tile_options(tile: object) -> None:
    resource = make_resource("/data/tile", "custom")
    assert resource.access_plan is not None
    resource = replace(
        resource,
        access_plan=replace(resource.access_plan, options={"tile": tile}),
    )

    with pytest.raises(ResourceAccessError, match="GDAL tile") as captured:
        assert resource.access_plan is not None
        GdalAdapter().open(resource.access_plan, FakeGdal())

    assert captured.value.__cause__ is None


def test_gdal_preserves_no_dataset_error() -> None:
    """GDAL's classified no-dataset result keeps its actionable recovery message."""

    class EmptyGdal:
        def OpenEx(
            self,
            uri: str,
            open_options: tuple[str, ...] = (),
        ) -> None:
            return None

    resource = make_resource("/data/unsupported.bin", "gml")

    with pytest.raises(
        ResourceAccessError,
        match="GDAL returned no dataset; verify the selected AccessPlan",
    ) as captured:
        assert resource.access_plan is not None
        GdalAdapter().open(resource.access_plan, EmptyGdal())

    assert captured.value.__cause__ is None


class FakeRasterio:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.drivers: list[str | None] = []

    def open(self, uri: str, driver: str | None = None) -> object:
        self.calls.append(uri)
        self.drivers.append(driver)
        return {"runtime": "rasterio"}


def test_rasterio_opens_cog_uri_directly() -> None:
    """COGのAccessPlanをdownloadせずRasterioへそのまま渡すために必要である。"""
    resource = make_resource("https://files.example/image.tif", "cog", remote=True)
    runtime = FakeRasterio()

    assert resource.access_plan is not None
    assert RasterioAdapter().open(resource.access_plan, runtime) == {
        "runtime": "rasterio"
    }
    assert runtime.calls == ["https://files.example/image.tif"]
    assert runtime.drivers == [None]


class FakePyogrio:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def read_dataframe(self, uri: str, **options: Any) -> object:
        self.calls.append((uri, options))
        return {"runtime": "pyogrio"}


def test_pyogrio_receives_explicit_encoding() -> None:
    """Sourceで確定したencodingを失わずpyogrioの既存I/Oへ委譲するために必要である。"""
    resource = make_resource("/data/rivers.shp", "shapefile", {"encoding": "cp932"})
    runtime = FakePyogrio()

    assert resource.access_plan is not None
    assert PyogrioAdapter().open(resource.access_plan, runtime) == {
        "runtime": "pyogrio"
    }
    assert runtime.calls == [("/data/rivers.shp", {"encoding": "cp932"})]


@pytest.mark.parametrize("layer", [None, "", " ", False])
def test_pyogrio_rejects_invalid_layer_before_reading(layer: object) -> None:
    plan = AccessPlan(
        kind="file", uri="/data/parks.gpkg", format="gpkg", options={"layer": layer}
    )
    runtime = FakePyogrio()
    with pytest.raises(ResourceAccessError, match="layer"):
        PyogrioAdapter().open(plan, runtime)
    assert runtime.calls == []


def test_pyogrio_forwards_layer_and_encoding_for_zip_member() -> None:
    plan = AccessPlan(
        kind="file",
        uri="/data/parks.zip",
        format="gpkg",
        options={
            "archive": "zip",
            "entry_point": "nested/parks.gpkg",
            "layer": "urban",
            "encoding": "UTF-8",
        },
    )
    runtime = FakePyogrio()
    PyogrioAdapter().open(plan, runtime)
    assert runtime.calls == [
        (
            "/vsizip//data/parks.zip/nested/parks.gpkg",
            {"layer": "urban", "encoding": "UTF-8"},
        )
    ]


def test_pyogrio_translates_selected_remote_zip_shapefile() -> None:
    """ZIPとmemberが確定したResourceをpyogrioへそのまま開ける形で渡す。"""
    resource = make_resource(
        "https://files.example/rivers.zip",
        "shapefile",
        {
            "archive": "zip",
            "encoding": "cp932",
            "access_options": {"entry_point": "data/rivers.shp"},
        },
    )
    resource = replace(
        resource,
        access_plan=AccessPlan(
            kind="file",
            uri=resource.uri,
            format=resource.format,
            media_type=resource.media_type,
            options={
                "archive": "zip",
                "entry_point": "data/rivers.shp",
                "encoding": "cp932",
            },
        ),
    )
    runtime = FakePyogrio()

    assert resource.access_plan is not None
    assert PyogrioAdapter().open(resource.access_plan, runtime) == {
        "runtime": "pyogrio"
    }
    assert runtime.calls == [
        (
            "/vsizip//vsicurl/https://files.example/rivers.zip/data/rivers.shp",
            {"encoding": "cp932"},
        )
    ]


def test_pyogrio_translates_selected_local_zip_shapefile() -> None:
    resource = make_resource("/data/rivers.zip", "shapefile", {"archive": "zip"})
    runtime = FakePyogrio()

    assert resource.access_plan is not None
    PyogrioAdapter().open(resource.access_plan, runtime)

    assert runtime.calls == [("/vsizip//data/rivers.zip", {})]


def test_pyogrio_selects_additional_explicit_vector_formats() -> None:
    """The shared explicit vector registry, not a four-format whitelist, selects pyogrio."""
    runtime = FakePyogrio()
    resource = replace(
        make_resource("/data/boundaries.gml", "gml"),
        access_plan=AccessPlan(
            kind="remote-dataset",
            uri="/data/boundaries.gml",
            format="gml",
            media_type="application/octet-stream",
        ),
    )

    assert resource.access_plan is not None
    assert PyogrioAdapter().supports(resource.access_plan) is True
    assert resource.access_plan is not None
    assert PyogrioAdapter().open(resource.access_plan, runtime) == {
        "runtime": "pyogrio"
    }
    assert runtime.calls == [("/data/boundaries.gml", {})]


def test_pyogrio_rejects_explicit_non_vector_formats() -> None:
    """An explicit format alone must not route a table through the vector runtime."""
    resource = make_resource("/data/records.csv", "csv")

    assert resource.access_plan is not None
    assert PyogrioAdapter().supports(resource.access_plan) is False


def test_execution_adapter_preserves_runtime_failure_as_cause() -> None:
    """OSSアクセス失敗をResourceAccessErrorへ分類しつつ元の例外を診断可能にするために必要である。"""
    runtime_error = OSError("cannot open dataset")

    class BrokenRasterio:
        def open(self, uri: str) -> object:
            raise runtime_error

    resource = make_resource("https://files.example/image.tif", "cog", remote=True)

    with pytest.raises(ResourceAccessError) as captured:
        assert resource.access_plan is not None
        RasterioAdapter().open(resource.access_plan, BrokenRasterio())

    assert captured.value.__cause__ is runtime_error


def test_gdal_handles_local_archive_and_resources_without_options() -> None:
    """local ZIPと通常Resourceをremote扱いせず、不要なoptionを付加しないために必要である。"""
    local = make_resource("/data/rivers.zip", "shapefile", {"archive": "zip"})
    local = replace(
        local,
        access_plan=AccessPlan(
            kind="file",
            uri=local.uri,
            format=local.format,
            media_type=local.media_type,
        ),
    )
    plain = make_resource("/data/rivers.shp", "shapefile")
    remote = make_resource("https://files.example/a.tif", "cog", remote=True)
    runtime = FakeGdal()

    assert local.access_plan is not None
    GdalAdapter().open(local.access_plan, runtime)
    assert plain.access_plan is not None
    GdalAdapter().open(plain.access_plan, runtime)
    assert remote.access_plan is not None
    GdalAdapter().open(remote.access_plan, runtime)

    assert runtime.calls == [
        ("/data/rivers.zip", ()),
        ("/data/rivers.shp", ()),
        ("https://files.example/a.tif", ()),
    ]


def test_execution_support_depends_on_resource_format() -> None:
    """実行Runtimeの有無と形式への対応を分離する。"""
    raster = make_resource("/data/a.tif", "cog", remote=True)
    vector = make_resource("/data/a.shp", "shapefile")

    assert raster.access_plan is not None
    assert RasterioAdapter().supports(raster.access_plan) is True
    assert vector.access_plan is not None
    assert RasterioAdapter().supports(vector.access_plan) is False
    assert vector.access_plan is not None
    assert PyogrioAdapter().supports(vector.access_plan) is True
    assert raster.access_plan is not None
    assert PyogrioAdapter().supports(raster.access_plan) is False
    assert vector.access_plan is not None
    assert GdalAdapter().supports(vector.access_plan) is True


def test_gdal_and_pyogrio_failures_are_classified() -> None:
    """各vector runtimeの外部例外を一貫してResourceAccessErrorへ変換するために必要である。"""
    failure = OSError("broken")

    class BrokenGdal:
        def OpenEx(self, uri: str, open_options: tuple[str, ...] = ()) -> object:
            raise failure

    class BrokenPyogrio:
        def read_dataframe(self, uri: str, **options: Any) -> object:
            raise failure

    resource = make_resource("/data/a.shp", "shapefile")

    with pytest.raises(ResourceAccessError) as gdal_error:
        assert resource.access_plan is not None
        GdalAdapter().open(resource.access_plan, BrokenGdal())
    with pytest.raises(ResourceAccessError) as pyogrio_error:
        assert resource.access_plan is not None
        PyogrioAdapter().open(resource.access_plan, BrokenPyogrio())
    assert gdal_error.value.__cause__ is failure
    assert pyogrio_error.value.__cause__ is failure


def test_pyogrio_driver_or_geometry_failures_are_resource_access_errors() -> None:
    """Selection and an environment-specific pyogrio read failure stay distinct."""
    failure = ValueError("GML driver is unavailable")

    class UnsupportedGmlPyogrio:
        def read_dataframe(self, uri: str, **options: Any) -> object:
            raise failure

    resource = make_resource("/data/boundaries.gml", "gml")

    assert resource.access_plan is not None
    assert PyogrioAdapter().supports(resource.access_plan) is True
    with pytest.raises(ResourceAccessError) as captured:
        assert resource.access_plan is not None
        PyogrioAdapter().open(resource.access_plan, UnsupportedGmlPyogrio())
    assert captured.value.__cause__ is failure


def test_execution_uses_only_the_selected_resource_plan() -> None:
    """Runtime Adapterが別候補を選び直さず選択済みURIだけを使う。"""
    resource = make_resource("/data/selected.shp", "shapefile")
    runtime = FakePyogrio()

    assert resource.access_plan is not None
    PyogrioAdapter().open(resource.access_plan, runtime)

    assert runtime.calls == [("/data/selected.shp", {})]


@pytest.mark.parametrize(
    "adapter",
    (GdalAdapter, JsonServiceAdapter, PyogrioAdapter, RasterioAdapter),
)
def test_builtin_runtime_adapters_implement_the_public_base(adapter: Any) -> None:
    assert issubclass(adapter, RuntimeAdapter)


def test_public_execution_base_requires_its_contract() -> None:
    class IncompleteAdapter(RuntimeAdapter):
        pass

    with pytest.raises(TypeError, match="abstract"):
        cast(Any, IncompleteAdapter)()
