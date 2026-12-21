from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image
from streamlit.testing.v1 import AppTest

import rhinestone as rs

APP = Path(__file__).parents[1] / "app.py"


def test_search_select_and_plan():
    # Static built-in provider: actual Core call, no external connection.
    results = rs.search(text="標準地図", providers=[rs.ProviderId.GSI], limit=5)
    assert results
    with patch("rhinestone.search", return_value=results) as search:
        app = AppTest.from_file(str(APP)).run()
        assert not app.exception
        assert search.call_count == 0
        app.text_input[0].set_value("標準地図")
        app.multiselect[0].set_value(["国土地理院"])
        app.button[0].click().run()
        assert not app.exception
        assert search.call_count == 1
        assert search.call_args.kwargs["providers"] == ["gsi"]
        assert app.selectbox[0].value is None
        app.selectbox[0].select_index(0).run()
        assert not app.exception
        assert search.call_count == 1
        assert any("resource = results" in item.value for item in app.code)
        preview = next(
            item for item in app.button if item.label == "実データをプレビュー"
        )
        image = BytesIO()
        Image.new("RGB", (256, 256)).save(image, format="PNG")
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = (
            image.getvalue()
        )
        with patch("urllib.request.build_opener", return_value=opener):
            preview.click().run()
        assert not app.exception
        assert search.call_count == 1
        request = opener.open.call_args.args[0]
        assert request.full_url == (
            "https://cyberjapandata.gsi.go.jp/xyz/std/8/227/100.png"
        )


def test_empty_selection_and_empty_results():
    with patch("rhinestone.search", return_value=rs.SearchResults({})) as search:
        app = AppTest.from_file(str(APP)).run()
        app.multiselect[0].set_value([])
        app.button[0].click().run()
        assert search.call_count == 0
        assert app.warning
        app.multiselect[0].set_value(["国土地理院"])
        app.button[0].click().run()
        assert search.call_count == 1
        assert any("結果0件" in item.value for item in app.info)
        assert not app.exception
