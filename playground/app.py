"""Public, bounded Rhinestone search playground (not part of Core)."""

import base64
import json
import sys
from pathlib import Path

import pydeck as pdk
import streamlit as st

import rhinestone as rs
from rhinestone.errors import RhinestoneError

# Community Cloud runs this nested script without the repository root on sys.path.
repository_root = str(Path(__file__).resolve().parents[1])
if repository_root not in sys.path:
    sys.path.insert(0, repository_root)

from playground import preview  # noqa: E402

PROVIDERS = {
    "G空間情報センター": "geospatial-jp",
    "横断CKAN検索": "search-ckan-jp",
    "PLATEAU": "plateau",
    "国土地理院": "gsi",
    "JAXA 降水量": "jaxa-gsmap-preview",
    "JAXA 標高": "jaxa-aw3d-preview",
    "JAXA 土地被覆": "jaxa-hrlulc-preview",
}


def render_preview(items):
    for item in items:
        if item.get("name"):
            st.text(item["name"])
        if item["kind"] == "image":
            st.image(base64.b64decode(item["image"]))
        elif item["kind"] == "vector" and item["features"]:
            longitude, latitude = item["center"]
            st.pydeck_chart(
                pdk.Deck(
                    layers=[
                        pdk.Layer(
                            "GeoJsonLayer",
                            {"type": "FeatureCollection", "features": item["features"]},
                            get_fill_color=[37, 99, 235, 100],
                            get_line_color=[37, 99, 235, 220],
                            get_point_radius=80,
                            line_width_min_pixels=1,
                        )
                    ],
                    initial_view_state=pdk.ViewState(
                        longitude=longitude, latitude=latitude, zoom=8
                    ),
                    map_style="light",
                )
            )
        if item.get("rows"):
            st.dataframe(item["rows"], hide_index=True)
        if item.get("layers"):
            st.text("レイヤー: " + ", ".join(item["layers"]))
        st.caption(item["note"])


def diagnostic_rows(results):
    return [
        {
            "提供元": item.source_id,
            "理由": item.reason,
            "対象外条件": ", ".join(sorted(item.skipped_conditions)),
            "不足条件": ", ".join(sorted(item.missing_conditions)),
            "失敗分類": item.failure_type or "",
            "詳細": item.detail or "",
            "除外件数": item.excluded_count,
        }
        for item in results.diagnostics
    ]


def main():
    st.set_page_config(page_title="Rhinestone Playground", layout="wide")
    st.title("Rhinestone Playground")
    st.caption("日本の公開データを検索し、配布単位のResourceとAccessPlanを確認する。")
    with st.form("search"):
        left, right = st.columns(2)
        text = left.text_input("キーワード", value="公園", max_chars=150)
        area = right.text_input("地域（任意）", max_chars=80)
        providers = left.multiselect(
            "提供元（APIキー不要）", list(PROVIDERS), default=["横断CKAN検索"]
        )
        formats = right.multiselect("形式（任意）", [item.value for item in rs.Format])
        limit = st.slider("提供元ごとの最大結果数", 1, 20, 5)
        submitted = st.form_submit_button("検索", type="primary")

    if submitted:
        for key in ("results", "query", "selection", "preview_result", "manual_format"):
            st.session_state.pop(key, None)
        if not providers:
            st.warning("提供元を1つ以上選んでください。")
        elif not text.strip() and not area.strip() and not formats:
            st.warning("キーワード・地域・形式のいずれかを指定してください。")
        else:
            params = {
                "text": text.strip() or None,
                "area": area.strip() or None,
                "providers": [PROVIDERS[name] for name in providers],
                "format": tuple(rs.Format(value) for value in formats) or None,
                "limit": limit,
            }
            try:
                with st.spinner("提供元を検索中…"):
                    st.session_state.results = rs.search(**params)
                    st.session_state.query = params
            except RhinestoneError:
                st.error("検索できませんでした。入力条件を確認して再試行してください。")

    results = st.session_state.get("results")
    if results is None:
        st.info("条件を入力して検索してください。")
        return
    st.subheader(f"検索結果：{len(results)}件")
    diagnostics = diagnostic_rows(results)
    if diagnostics:
        st.warning("適用できない条件・提供元の失敗・部分検索などの診断があります。")
        with st.expander("検索診断", expanded=not results):
            st.dataframe(diagnostics, hide_index=True)
    if not results:
        st.info("結果0件。検索診断と検索条件を確認してください。")
        return

    grouped = [
        (source, index, resource)
        for source, resources in results.items()
        for index, resource in enumerate(resources)
    ]
    st.dataframe(
        [
            {
                "No.": i + 1,
                "タイトル": resource.title,
                "提供元": source,
                "形式": resource.format or "不明",
                "配布URI": resource.uri,
            }
            for i, (source, _, resource) in enumerate(grouped)
        ],
        hide_index=True,
    )
    selected = st.selectbox(
        "詳細を確認するResource",
        range(len(grouped)),
        index=None,
        format_func=lambda i: f"{i + 1}. {grouped[i][2].title}",
        key="selection",
    )
    if selected is None:
        return
    source, index, resource = grouped[selected]
    st.subheader("Resource詳細")
    st.text(resource.title)
    st.text(resource.description or "説明なし")
    st.json(
        {
            "provider": resource.reference.provider_id,
            "discovered_by": source,
            "uri": resource.uri,
            "format": resource.format,
            "media_type": resource.media_type,
            "publisher": resource.metadata.publisher,
            "license": resource.metadata.license,
            "updated_at": str(resource.metadata.updated_at or ""),
        }
    )
    params = dict(st.session_state.query)
    search_formats = params.pop("format")
    args = [f"{key}={value!r}" for key, value in params.items()]
    if search_formats:
        values = ", ".join(f"rs.Format.{value.name}" for value in search_formats)
        args.append(f"format=({values},)")
    open_example = ""
    if resource.access_plan is not None:
        if resource.format in {
            "shapefile",
            "geojson",
            "gpkg",
            "gml",
            "kml",
            "flatgeobuf",
        }:
            open_example = '\n# ベクターを開く例（pyogrioをインストール済みの場合）\nimport pyogrio\ndata = resource.open("pyogrio", runtime=pyogrio)'
        elif resource.format in {"geotiff", "cog"}:
            open_example = '\n# ラスターを開く例（rasterioをインストール済みの場合）\nimport rasterio\nwith resource.open("rasterio", runtime=rasterio) as data:\n    print(data.width, data.height)'
    st.code(
        "import rhinestone as rs\n"
        f"results = rs.search({', '.join(args)})\n"
        f"resource = results[{source!r}][{index}]\n"
        f"assert resource.uri == {resource.uri!r}\n"
        "plan = resource.access_plan" + open_example,
        language="python",
    )
    plan = resource.access_plan
    if plan is None:
        st.info("このResourceにはAccessPlanがありません。")
    else:
        payload = json.dumps(plan.to_dict(), ensure_ascii=False, indent=2)
        st.download_button(
            "AccessPlan JSONを取得", payload, "access-plan.json", "application/json"
        )
        with st.expander("AccessPlan"):
            st.json(payload)
    plan_data = plan.to_dict() if plan is not None and not resource.local_path else None
    kind = preview.plan_kind(plan_data)
    if (
        kind is None
        and plan is None
        and resource.uri.startswith(("https://", "http://"))
        and not resource.local_path
    ):
        manual_format = st.selectbox(
            "プレビュー形式（AccessPlanのない配布物は明示指定）",
            sorted(
                set(preview.VECTOR)
                | set(preview.RASTER)
                | set(preview.TABLE)
                | {"zip", "wms", "mvt"}
            ),
            index=None,
            key="manual_format",
        )
        if manual_format:
            # Downstream preview request only; do not fabricate a Core AccessPlan.
            plan_data = {
                "uri": resource.uri,
                "kind": "file",
                "format": manual_format,
                "options": {},
            }
            kind = preview.plan_kind(plan_data)
    if kind is None:
        st.info(
            "公開デモで開ける配布形式・AccessPlanではありません。Planがある場合は手元で取得できます。"
        )
        return
    st.caption(
        "プレビューは取得32MiB・展開64MiB・最大500地物・40秒以内。配布元の利用条件に従ってください。"
    )
    params = {}
    if kind == "tile":
        cols = st.columns(3)
        params = {
            "longitude": cols[0].number_input(
                "経度", -180.0, 180.0, 139.75, key="tile_lon"
            ),
            "latitude": cols[1].number_input(
                "緯度", -85.0, 85.0, 35.68, key="tile_lat"
            ),
            "zoom": cols[2].slider("ズーム", 0, 22, 8, key="tile_zoom"),
        }
    elif kind == "wms":
        params["layer"] = st.text_input(
            "WMSレイヤー名（空欄で取得可能なレイヤー一覧）", max_chars=200
        )
    identity = (selected, repr(plan_data), repr(params))
    if st.button("実データをプレビュー"):
        st.session_state.pop("preview_result", None)
        try:
            with st.spinner("データ取得・プレビュー生成中…"):
                items = preview.run_preview(plan_data, **params)
            st.session_state.preview_result = (identity, items)
        except preview.PreviewError as error:
            st.error(str(error))
    cached = st.session_state.get("preview_result")
    if cached and cached[0] == identity:
        render_preview(cached[1])


if __name__ == "__main__":
    main()
