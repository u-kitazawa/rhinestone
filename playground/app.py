"""Public, bounded Rhinestone search playground (not part of Core)."""

import json
from io import BytesIO
from urllib.request import HTTPRedirectHandler, Request, build_opener

import pydeck as pdk
import streamlit as st
from PIL import Image

import rhinestone as rs
from rhinestone.errors import RhinestoneError

PROVIDERS = {
    "G空間情報センター": "geospatial-jp",
    "横断CKAN検索": "search-ckan-jp",
    "PLATEAU": "plateau",
    "国土地理院": "gsi",
    "JAXA 降水量": "jaxa-gsmap-preview",
    "JAXA 標高": "jaxa-aw3d-preview",
    "JAXA 土地被覆": "jaxa-hrlulc-preview",
}
PARKS = (
    "https://nasu-ckan.s3.amazonaws.com/ckan/resources/"
    "d94a1299-e0fb-4c9a-9a9f-aac7dcb97763/011201.json"
)
GSI = "https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png"
TILE = "https://cyberjapandata.gsi.go.jp/xyz/std/8/227/100.png"
MAX_BYTES = 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def bounded_sample(url):
    # Never use arbitrary provider-supplied URLs as server-side fetch targets.
    if url not in {PARKS, TILE}:
        raise ValueError("未登録のプレビューURL")
    request = Request(url, headers={"User-Agent": "rhinestone-playground"})
    with build_opener(NoRedirect()).open(request, timeout=10) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("プレビューの容量上限を超えています")
    return data


def preview_kind(resource):
    plan = resource.access_plan
    if plan is None or plan.credential or resource.local_path:
        return None
    if plan.uri == PARKS and plan.kind == "file" and plan.format == "geojson":
        return "parks"
    if (
        plan.uri == GSI
        and plan.kind == "remote-dataset"
        and resource.reference.provider_id == "gsi"
    ):
        return "tile"
    return None


def render_preview(kind):
    if kind == "parks":
        document = json.loads(bounded_sample(PARKS))
        if document.get("type") != "FeatureCollection":
            raise ValueError("GeoJSON FeatureCollectionではありません")
        points = []
        for feature in document["features"][:100]:
            geometry = feature.get("geometry") or {}
            if geometry.get("type") == "Point":
                lon, lat = geometry["coordinates"][:2]
                if -180 <= lon <= 180 and -90 <= lat <= 90:
                    points.append({"lon": lon, "lat": lat})
        if not points:
            raise ValueError("表示できる地点がありません")
        st.pydeck_chart(
            pdk.Deck(
                layers=[
                    pdk.Layer(
                        "ScatterplotLayer",
                        points,
                        get_position="[lon, lat]",
                        get_fill_color=[37, 99, 235, 210],
                        get_radius=80,
                    )
                ],
                initial_view_state=pdk.ViewState(
                    longitude=points[0]["lon"], latitude=points[0]["lat"], zoom=11
                ),
                map_style=None,
            )
        )
        st.caption("那須塩原市「公園 都市整備施設」 CC BY 2.1 JP・最大100地点")
    elif kind == "tile":
        image = bounded_sample(TILE)
        if not image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("PNGではありません")
        with Image.open(BytesIO(image)) as tile:
            if tile.format != "PNG" or tile.size != (256, 256):
                raise ValueError("想定外のタイルサイズ")
            st.image(tile.copy())
        st.caption("出典: 国土地理院 標準地図（固定位置 z=8, x=227, y=100）")


def diagnostic_rows(results):
    return [
        {
            "提供元": item.source_id,
            "理由": item.reason,
            "対象外条件": ", ".join(sorted(item.skipped_conditions)),
            "不足条件": ", ".join(sorted(item.missing_conditions)),
            "失敗分類": item.failure_type or "",
            "詳細": item.detail or "",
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
        for key in ("results", "query", "selection"):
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
    st.code(
        "import rhinestone as rs\n"
        f"results = rs.search({', '.join(args)})\n"
        f"resource = results[{source!r}][{index}]\n"
        f"assert resource.uri == {resource.uri!r}\n"
        "plan = resource.access_plan",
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
    kind = preview_kind(resource)
    if kind is None:
        st.info(
            "この配布物は公開デモのプレビュー対象外です。Planから手元で取得できます。"
        )
    elif st.button("実データをプレビュー"):
        try:
            with st.spinner("確認済み配布物を取得中…"):
                render_preview(kind)
        except (OSError, ValueError, KeyError, TypeError):
            st.error(
                "プレビューを取得できませんでした。配布元や形式を確認してください。"
            )


if __name__ == "__main__":
    main()
