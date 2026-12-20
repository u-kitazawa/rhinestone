# 札幌市の小学校の取りこぼしを調べる（#307）

通常の評価と同じ札幌市・上限10件で、G空間情報センターと search.ckan.jp を個別に測る。各提供元で次の4条件を比較する。

| 検索語 | PYOGRIO指定 | 形式指定なし |
|---|---|---|
| 小学校 | 通常評価 | 形式条件だけを解除 |
| 学校 | 語だけを上位語に変更 | 両方を変更 |

[北海道の学校データ](https://www.geospatial.jp/ckan/dataset/8a1f5eb3-dca4-4ba5-8d84-cf6a31a56bff/resource/1a6f4420-2f9a-4f7c-9043-52b7cca64df9)を既知の正解の一つとして使う。データセットIDと配布IDの組を照合し、最初に出現する順位を `target_rank` に記録する。正常かつ診断のない検索に限り `target_found` を真偽で示す。障害や部分検索などは null とし、診断と件数を併記する。別の正解候補や個々の形式の読込可否は採点しない。

## 実行方法

通常のPRでは合成応答を使い、検索語・形式条件の独立性、対象IDと順位、障害時の保留、属性・位置の照合を検査する。属性・位置のテストには GeoPandas が必要。

```sh
uv run pytest tests/evaluation/test_school.py --no-cov
uv run python -m tests.evaluation.school
```

下のコマンドは外部の検索APIを呼ぶ。週次・手動の実データ評価では `--baseline results/report.jsonl` で同じ実行の通常検索2件を再利用し、追加6検索を行う。結果は評価Artifact内の `school.json` に保存し、元の57検索の集計から分離する。検索結果の配布ファイルはダウンロードしない。

上記の配布を信頼できるローカルファイルとして用意した場合、検索と合わせて内容を再確認できる。

```sh
uv run --with pyogrio --with geopandas python -m tests.evaluation.school --geojson p29-13_01.geojson
```

`local_sample` には全行数と、行政区域コード01101〜01110、学校分類16001、名称に「小学校」を含み、札幌市の評価範囲内にある点の数を記録する。分校を含む。配布物の更新に備え、行数は固定しない。検索での出現と手元のファイルの検証は独立している。
