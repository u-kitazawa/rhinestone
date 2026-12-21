import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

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
        with patch(
            "playground.preview.run_preview",
            return_value=[
                {"kind": "table", "rows": [{"a": 1}], "note": "test preview"}
            ],
        ) as run:
            preview.click().run()
        assert not app.exception
        assert search.call_count == 1
        assert run.call_args.args[0]["uri"] == results[0].uri
        assert run.call_args.kwargs["zoom"] == 8
        assert any("test preview" in item.value for item in app.caption)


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


def test_cloud_startup_without_repository_on_import_path(tmp_path):
    # Isolated Python reproduces Community Cloud's nested entrypoint import path.
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; from streamlit.testing.v1 import AppTest; "
            "app = AppTest.from_file(sys.argv[1]).run(); "
            "assert not app.exception, app.exception; "
            "assert app.title[0].value == 'Rhinestone Playground'",
            str(APP.resolve()),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
