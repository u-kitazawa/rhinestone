"""Build the bundled index of National Land Numerical Information downloads.

MLIT publishes no machine-readable listing, so this maintainer tool reads the
official dataset pages. It is run by hand, its output is reviewed like source
code, and the library never parses HTML at runtime. Where a row declares no
format, the ZIP directory of the newest distribution per dataset and area is
read with HTTP Range requests to find the data file it contains.

    python scripts/generate_ksj_index.py --cache /tmp/ksj-cache
"""

import argparse
import gzip
import io
import json
import re
import time
import zipfile
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from rhinestone.adapters.knowledge._japan_administrative_areas import (
    JAPAN_ADMINISTRATIVE_AREAS,
)

INDEX_PAGE = "https://nlftp.mlit.go.jp/ksj/index.html"
OUTPUT = Path(__file__).parents[1] / "src/rhinestone/catalogs/ksj_index.json.gz"
_DOWNLOAD = re.compile(r"DownLd\('[^']*',\s*'([^']*)',\s*'([^']*)'")
_ERAS = {"昭和": 1925, "平成": 1988, "令和": 2018}
_INTERVAL = 0.3
_MAX_LAYERS = 10
# Zoning ZIPs hold one GeoJSON per municipality, under Japanese directory names.
_MUNICIPAL = re.compile(r"A29-\d{2}_(\d{5})\.geojson$")
_MUNICIPALITIES = {
    area.code[:5]: area.canonical_name for area in JAPAN_ADMINISTRATIVE_AREAS
}


def _layer(member: str) -> str:
    """Name a layer by its municipality when the file name carries its code."""
    match = _MUNICIPAL.search(member)
    return (match and _MUNICIPALITIES.get(match.group(1))) or Path(member).stem


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self.rows: list[tuple[list[str], list[tuple[str, str]]]] = []
        self._cells: list[str] | None = None
        self._files: list[tuple[str, str]] = []
        self._text: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._cells, self._files = [], []
        elif tag in ("td", "th", "title"):
            self._text = []
        match = _DOWNLOAD.search(dict(attrs).get("onclick") or "")
        if match:
            self._files.append((match.group(1), match.group(2)))

    def handle_data(self, data: str) -> None:
        if self._text is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th", "title") and self._text is not None:
            value = " ".join("".join(self._text).split())
            if tag == "title":
                self.title = value
            elif self._cells is not None:
                self._cells.append(value)
            self._text = None
        elif tag == "tr" and self._cells is not None:
            self.rows.append((self._cells, self._files))
            self._cells = None


def _get(url: str, headers: dict[str, str] | None = None) -> tuple[bytes, int]:
    for attempt in range(3):
        time.sleep(_INTERVAL * (1 + attempt * 10))
        try:
            with urlopen(Request(url, headers=headers or {}), timeout=90) as response:
                total = response.headers.get("Content-Range", "/0").split("/")[-1]
                return response.read(), int(total)
        except OSError:
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


def _cached(url: str, cache: Path) -> str:
    path = cache / url.rsplit("/", 1)[-1]
    if not path.exists():
        path.write_bytes(_get(url)[0])
    return path.read_text(encoding="utf-8", errors="replace")


def _year(cells: list[str]) -> int | None:
    for cell in cells:
        if western := re.search(r"(\d{4})年", cell):
            return int(western.group(1))
        if era := re.search(r"(昭和|平成|令和)(\d+|元)年", cell):
            number = 1 if era.group(2) == "元" else int(era.group(2))
            return _ERAS[era.group(1)] + number
    return None


def _declared_format(cells: list[str]) -> str | None:
    for cell in cells[1:]:
        lowered = cell.lower()
        if "シェープ" in cell:
            return "shapefile"
        if "geojson" in lowered:
            return "geojson"
        if "gml" in lowered and "形式" in cell:
            return "gml"
    return None


class _Tail(io.RawIOBase):
    """Seekable view of a remote file that fetches only the bytes it reads."""

    def __init__(self, url: str) -> None:
        self._url = url
        self._tail, self._size = _get(url, {"Range": "bytes=-65536"})
        self._offset = 0

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._offset

    def seek(self, offset: int, whence: int = 0) -> int:
        base = (0, self._offset, self._size)[whence]
        self._offset = base + offset
        return self._offset

    def read(self, size: int = -1) -> bytes:
        end = self._size if size < 0 else min(self._size, self._offset + size)
        start = self._size - len(self._tail)
        if self._offset >= start:
            data = self._tail[self._offset - start : end - start]
        else:
            data = _get(self._url, {"Range": f"bytes={self._offset}-{end - 1}"})[0]
        self._offset += len(data)
        return data


def _members(url: str) -> list[list[str]]:
    """Return each layer of a ZIP, preferring Shapefile and UTF-8 copies.

    Archives with more than ``_MAX_LAYERS`` files split one layer by place or
    time, so they are left undeclared.
    """
    with zipfile.ZipFile(_Tail(url)) as archive:
        listed = archive.namelist()
    municipal = [name for name in listed if _MUNICIPAL.search(name)]
    if municipal:
        return [["geojson", name] for name in sorted(municipal)]
    names = [name for name in listed if name.isascii()]
    for suffix, format_name in ((".shp", "shapefile"), (".geojson", "geojson")):
        found = [name for name in names if name.lower().endswith(suffix)]
        if found:
            found = [name for name in found if "utf-8/" in name.lower()] or found
            if len(found) > _MAX_LAYERS:
                return []
            return [[format_name, name] for name in sorted(found)]
    return []


def build(cache: Path) -> dict[str, object]:
    cache.mkdir(parents=True, exist_ok=True)
    links = re.findall(
        r'href="([^"#]*datalist/KsjTmplt[^"#]*)',
        _get(INDEX_PAGE)[0].decode("utf-8-sig"),
    )
    datasets: dict[str, dict[str, object]] = {}
    files: dict[str, list[object]] = {}
    for url in sorted({urljoin(INDEX_PAGE, link) for link in links}):
        page = _Page()
        page.feed(_cached(url, cache))
        code = url.rsplit("KsjTmplt-", 1)[1].removesuffix(".html")
        terms = next(
            (
                cells[1]
                for cells, _ in page.rows
                if len(cells) > 1 and cells[0] == "このデータの使用許諾条件"
            ),
            None,
        )
        rows = [(cells, found) for cells, found in page.rows if found]
        if not rows:
            continue
        datasets[code] = {
            "title": page.title.split("|")[-1].strip(),
            "page": url,
            "terms": terms,
        }
        for cells, found in rows:
            for name, href in found:
                uri = urljoin(url, href)
                files.setdefault(
                    uri,
                    [
                        code,
                        cells[0],
                        _year(cells),
                        name,
                        uri,
                        _declared_format(cells),
                        None,
                        None,
                    ],
                )
    newest: dict[tuple[str, str], list[object]] = {}
    for entry in files.values():
        code, area, year = str(entry[0]), str(entry[1]), entry[2]
        if entry[5] is not None or area.isdigit() or not isinstance(year, int):
            continue
        key = (code.split("-")[0], area)
        if key not in newest or year > int(str(newest[key][2])):
            newest[key] = entry
    # Keeping inspected members makes an interrupted run resumable.
    inspected_path = cache / "members.json"
    inspected: dict[str, list[list[str]]] = (
        json.loads(inspected_path.read_text()) if inspected_path.exists() else {}
    )
    layered: list[list[object]] = []
    for number, entry in enumerate(newest.values(), 1):
        uri = str(entry[4])
        if uri not in inspected:
            try:
                inspected[uri] = _members(uri)
            except (OSError, zipfile.BadZipFile) as error:
                print(f"not inspected: {uri}: {type(error).__name__}", flush=True)
                continue
        members = inspected[uri]
        for format_name, member in members:
            # A layer name is only needed to tell siblings apart.
            layer = _layer(member) if len(members) > 1 else None
            layered.append([*entry[:5], format_name, member, layer])
        if number % 100 == 0 or number == len(newest):
            inspected_path.write_text(json.dumps(inspected))
            print(f"inspected {number}/{len(newest)}", flush=True)
    expanded = {str(entry[4]) for entry in layered}
    kept = [entry for entry in files.values() if str(entry[4]) not in expanded]
    return {
        "generated": date.today().isoformat(),
        "datasets": datasets,
        "files": sorted([*kept, *layered], key=lambda item: (item[4], str(item[6]))),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    index = build(parser.parse_args().cache)
    payload = json.dumps(index, ensure_ascii=False, separators=(",", ":"))
    OUTPUT.write_bytes(gzip.compress(payload.encode(), mtime=0))
    print(f"{len(index['files'])} files -> {OUTPUT.stat().st_size} bytes")  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
