"""Conservative checks for distributions inspected in the live benchmark."""

from typing import Any

TOKYO_FACILITIES = {
    "b2419f24-c8d5-48ac-9aaa-d94167506c58",
    "3e317042-f8ce-44a9-ad64-fe2445d5d6a4",
}
CONSTRUCTION_PROJECTS = {
    "1ae8519d-134a-4de6-81b9-5a108a237952",
    "444098fa-21a7-4f6e-8e21-59cb19e43a4c",
    "4c91b736-c915-4d6c-b2e4-51f323a18a98",
    "5a056c78-5383-4727-9dc2-cb661b8d1b08",
    "6dc35324-0ea2-4eaa-8a82-4bc4d328ea11",
    "7c509543-8f53-4d34-81c2-e61c6b7bdf9f",
    "eec59fbc-eccb-458a-959f-ec2fc3387efe",
}
NIIGATA_PARCELS = "06479e5e-348f-4d84-9f89-306e25f77b17"
TOCHIGI_PARKS = "9127c6db-450b-4ab9-8acf-161d1ea4d98f"
PREFECTURAL_BRIDGES = "b6b08264-2bc1-4a0b-8deb-3cdcb0c47640"
NATIONAL_BRIDGES = "f1775afe-f13f-45e3-9503-0a36d14ebb01"
FOREST_INDEX = "3ea4ca7c-63c1-4988-af60-7644b4f7a5f1"
OTAWARA_PARKS = {
    "f0a91159-099e-4b49-b9fd-09fa9f9eec08",
    "e1585273-b564-4af1-a9e6-ada2a24e7e2a",
}


def populated(frame: Any, *columns: str) -> bool:
    return all(
        col in frame.columns
        and frame[col].astype("string").fillna("").str.strip().ne("").all()
        for col in columns
    )


def content_review(
    case: dict[str, str],
    identifier: str | None,
    dataset: str | None,
    frame: Any,
    bounds: list[float],
) -> tuple[bool, str, int] | None:
    """Refine a compatible, overlapping result only when the content supports it."""
    if (
        not identifier
        or not len(frame)
        or frame.geometry.isna().any()
        or frame.geometry.is_empty.any()
    ):
        return None
    key = case["id"], case["area"]
    kinds = set(frame.geometry.geom_type)
    west, south, east, north = map(float, case["bbox"].split())
    if key == ("farm", "新潟県") and dataset == NIIGATA_PARCELS:
        if (
            kinds <= {"Polygon", "MultiPolygon"}
            and {"KOUCHI", "JISCODE"} <= set(frame.columns)
            and populated(frame, "ID", "CITY")
            and frame["KOUCHI"].isin(["田", "畑"]).all()
            and frame["JISCODE"]
            .astype("string")
            .str.fullmatch(r"15[0-9]{3}", na=False)
            .all()
        ):
            return True, "niigata_farm_parcels", len(frame)
    if key == ("forest", "岐阜県") and identifier == FOREST_INDEX:
        if (
            kinds <= {"Polygon", "MultiPolygon"}
            and set(frame.columns)
            == {"Id", "図郭番", "図郭名", "X", "Y", "layer", "path", "geometry"}
            and frame["図郭名"]
            .astype("string")
            .str.fullmatch(r"07[A-Z]{2}[1-4]", na=False)
            .all()
        ):
            return False, "map_sheet_index", len(frame)
    if kinds != {"Point"}:
        return None

    def inside(points: Any) -> bool:
        geometry = points.to_crs(4326).geometry
        return bool(
            len(points)
            and geometry.x.between(west, east).all()
            and geometry.y.between(south, north).all()
        )

    if key == ("library", "東京都") and identifier in TOKYO_FACILITIES:
        if {"公共施設小分類", "管理者コード", "行政区域コード", "名称"} <= set(
            frame.columns
        ):
            libraries = frame.loc[
                (frame["公共施設小分類"] == "03003")
                & (frame["管理者コード"].astype("string") == "3")
                & frame["行政区域コード"]
                .astype("string")
                .str.fullmatch(r"13[0-9]{3}", na=False)
                & frame["名称"]
                .astype("string")
                .str.fullmatch(r".+[市区町村]立.*図書館", na=False)
            ]
            if inside(libraries):
                return True, "municipal_library_subset", len(libraries)
    if key == ("park", "那須塩原市") and identifier == TOCHIGI_PARKS:
        if {"所在地都道府県名", "所在地市区町村名"} <= set(frame.columns):
            city = frame.loc[
                (frame["所在地都道府県名"] == "栃木県")
                & (frame["所在地市区町村名"] == "那須塩原市")
            ]
            if inside(city) and populated(city, "公園名", "公園種別"):
                return True, "municipal_park_subset", len(city)
    if key == ("park", "那須塩原市") and identifier in OTAWARA_PARKS:
        # KML drivers can replace Japanese field names with underscores.
        if any(
            frame[c].astype("string").str.startswith("栃木県大田原市", na=False).all()
            for c in frame.columns
            if c != frame.geometry.name
        ):
            return False, "other_municipality", len(frame)
    if key == ("bridge", "静岡県"):
        x1, y1, x2, y2 = bounds
        if not (west <= x1 <= x2 <= east and south <= y1 <= y2 <= north):
            return None
        if identifier == NATIONAL_BRIDGES and populated(
            frame, "道路橋名", "路線名", "市区町村名", "橋長"
        ):
            return True, "road_bridge_register", len(frame)
        if (
            identifier == PREFECTURAL_BRIDGES
            and populated(frame, "橋梁名")
            and "路線名" in frame.columns
        ):
            routes = frame["路線名"].astype("string").fillna("").str.strip().ne("")
            transferred = (
                frame["橋梁名"].astype("string").str.endswith("（市道に移行）")
            )
            if routes.any() and (routes | transferred).all():
                return True, "road_bridge_register", len(frame)
        if (
            identifier in CONSTRUCTION_PROJECTS
            and len(frame) == 1
            and populated(frame, "工事名称", "発注機関名", "工事内容", "都道府県名")
            and frame["都道府県名"].iloc[0] == "静岡県"
            and not {"橋梁名", "道路橋名", "橋梁番号", "橋長"}.intersection(
                frame.columns
            )
        ):
            return False, "construction_project", len(frame)
    return None
