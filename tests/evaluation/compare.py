"""Render the weekly evaluation summary without publishing catalog text."""

import json
import sys
from pathlib import Path

from .__main__ import Row, queries, scenarios, summary
from .distributions import EVACUATION_ID


def signature(runs: list[Row]) -> str:
    return json.dumps(
        [[r["case"], r["query"], sorted(r["hosts"]), r.get("policy")] for r in runs],
        sort_keys=True,
    )


def metrics(runs: list[Row]) -> dict[str, float | None]:
    report = summary(runs)
    search = report["search"]
    hits = report["hit_at_10"]
    reads = report["read"]
    return {
        "検索数": len(runs),
        "正常0件": search["empty"],
        "部分検索": search["partial_search"],
        "検索障害等": len(runs)
        - search["ok"]
        - search["empty"]
        - search["partial_search"],
        "中央値(s)": report["median_s"],
        "p95(s)": report["p95_s"],
        "候補": report["returned"],
        "読込成功": reads["ok"],
        "読込失敗": reads["error"] + reads["environment"],
        "未読": reads["skipped"],
        "一致": report["matched"],
        "不一致": report["rejected"],
        "未判定": report["unjudged"],
        "上位10件に正解あり": hits["hit"],
        "正解なし": hits["miss"],
        "判定保留": hits["unknown"],
    }


def render(current: list[Row], previous: list[Row]) -> str:
    lines = ["## 実データ評価", ""]
    if any(
        item.get("dataset") == EVACUATION_ID and item.get("read") == "ok"
        for run in current
        for item in run["results"]
    ):
        lines.extend(
            [
                "[国土地理院ウェブサイト](https://www.gsi.go.jp/bousaichiri/hinanbasho.html)の「指定緊急避難場所データ」をAIGIDが加工した配布を使用し、Rhinestoneで評価結果を集計しました。",
                "",
            ]
        )
    if not previous:
        lines.append("前回の記録がないため今回の値のみ表示します。")
    elif signature(current) != signature(previous):
        lines.append(
            "シナリオ・検索条件・読込対象・採点条件のいずれかが変わったため比較を省略します。"
        )
        previous = []
    else:
        lines.append("括弧内は同じブランチの前回成功時からの増減です。")
    lines.extend(
        [
            "",
            "未読・未判定を不一致に含めません。時間は部分検索を含み、障害を除きます。",
            "",
        ]
    )
    groups = {"全体": (current, previous)}
    for provider in sorted({r["provider"] for r in current}):
        groups[provider] = (
            [r for r in current if r["provider"] == provider],
            [r for r in previous if r["provider"] == provider],
        )
    lines.extend(
        ["| 指標 | " + " | ".join(groups) + " |", "|---|" + "---:|" * len(groups)]
    )
    values = [
        (metrics(now), metrics(old) if old else {}) for now, old in groups.values()
    ]
    for name in values[0][0]:
        cells = [name]
        for now, old in values:
            value = now[name]
            before = old.get(name)
            digits = 2 if name.endswith("(s)") else 0
            cell = "—" if value is None else f"{value:.{digits}f}"
            if value is not None and before is not None:
                cell += f" ({value - before:+.{digits}f})"
            cells.append(cell)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def read(path: Path) -> list[Row]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


if __name__ == "__main__":
    current_path, old_path = map(Path, sys.argv[1:])
    runs = read(current_path)
    expected = [(c["id"], q["providers"][0]) for c in scenarios() for q in queries(c)]
    if [(r["case"]["id"], r["provider"]) for r in runs] != expected:
        raise ValueError("Incomplete evaluation")
    print(render(runs, read(old_path) if old_path.exists() else []))
