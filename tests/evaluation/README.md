# 実データの評価テスト

[シナリオ表](scenarios.csv)の30件を固定して比較する。配布物の存在や現行実装の対応は前提にしない。

- ベクター27件は地域、検索語、期待する内容、許容する代替、地物の種類を指定する。G空間情報センターとsearch.ckan.jpでそれぞれ上位10配布物を調べる。PYOGRIO形式に限定する。
- ラスター3件は組み込みJAXAプレビューで富士山周辺の標高、関東周辺の土地被覆、日本周辺の降水量を調べる。地域は経緯度範囲で指定する。製品を固定しており自由語検索とは別に集計する。
- 以上の57検索は提供元ごとに独立して実行する。提供元間の順位は比較しない。
- 別途、合成データでGeoPackageとZIP内のGeoPackageに対するレイヤー指定を検査する。

## 実行

リポジトリのルートから実行する。通常のCIは外部サービスに接続しない。任意のGIS依存がない場合はGISライブラリを使うテストをスキップする。

```sh
uv run pytest tests/evaluation --no-cov
uv run --with pyogrio --with geopandas pytest tests/evaluation --no-cov -rx
uv run python -m tests.evaluation /tmp/search.jsonl
uv run --with geopandas --with pyogrio python -m tests.evaluation /tmp/parks.jsonl --case park --host nasu-ckan.s3.amazonaws.com
uv run --with rasterio python -m tests.evaluation /tmp/terrain.jsonl --case elevation --host s3.ap-northeast-1.wasabisys.com
uv run python -m tests.evaluation /tmp/parks.jsonl --score
```

検索だけを先に実行し、配布元、容量、利用条件を確認する。読み込みは信頼するHTTPSの初期ホスト名を `--host` で列挙した場合のみ行う。後述のG空間情報センターを除き、リダイレクト等はGDALに従う。ベクターは全件、ラスターは64×64の縮小読み込みで、通信量の上限は保証しない。必要なら管理されたCAファイルを `CURL_CA_BUNDLE` に指定する。
`--case` と `--host` は繰り返せる。結果は新規ファイルに検索ごとに1行追記する。定期実行には日時を含む別名を用いる。中断時は行数と対象を確認する。比較にはクリーンなコミット、同じ環境・条件・判定基準を使う。

## 採点

- `status` で正常0件、提供元の障害、検索例外を区別する。中央値と最近順位法のp95は正常0件と部分検索を含み、障害を除く。形式集計による部分検索は `partial_search` として別に集計し、上位10件の正否は保留する。診断の条件省略も確認する。
- `read` は未実行、環境の依存不足、エラー、成功を分ける。取得とデコードはRuntime内で一体のため合計時間を測る。エラー型だけで障害の責任を断定しない。
- `review` は一致が true、不一致が false、未判定が null。ベクターは空・地物種別違い・期待範囲と交差しないものを除外する。地域の矩形は[行政区域スナップショット](../../src/rhinestone/adapters/knowledge/japan_administrative_areas.json)（国土数値情報、共同通信社加工）から固定した。矩形の重なりだけでは正解にしない。既知の那須塩原市「公園 都市整備」の2配布IDは範囲内なら一致。ラスターは対象assetと有効画素の存在を検査し、画素値の科学的精度は評価しない。
- 未判定のベクターは元の記録を複製し、配布IDで実物を確認する。対象地域の地物と必要な属性が期待内容または許容代替を満たす場合のみ true、明確な対象外は false にして根拠を `note` に残す。例として横浜市の河川は河川中心線・河道面を認め、水門の点や道路中心線を除く。未読・不明は null のままにする。`--score` は再通信せず集計する。
- 上位10件に一致があれば hit、正常0件または全件不一致なら miss、その他は unknown。未判定を除外して精度を水増ししない。判定完了後に hit / (hit + miss)、matched / returned を比較する。
- レイヤー検査は GeoPackage と ZIP 内の GeoPackage で urban 10件の属性・形状を直接読み込みと比較する。未指定時は sports 5件、存在しない名前ではエラーになることも確認する。

## 読み込み範囲と判定根拠の監査

`--host www.geospatial.jp` でG空間情報センターの公開GeoJSONを認証なしで検査する。読み込みの可否と再利用条件を分け、ライセンス名・個別約款・制限欄の記載は評価対象の選別に使わない。非公開または料金区分が無償以外なら `access_restricted` とする。自動取得の可否は評価先を指定する際に確認する。共有するのは評価結果であり、配布ファイルは保存しない。

HTTPSに限定し、CKANの配布パス、拡張子、形式を照合する。クエリ付きの元URL、ZIP、8 MiB超は除外する。配布メタデータのサイズ、HTTPのContent-Length、受信バイト数の順に上限を確認する。

週次評価では `--host gsic-opendata.s3.amazonaws.com` と `--host ckan-storage.s3.amazonaws.com` も指定する。上記のG空間情報センターから指定済みの両バケットのいずれかへのHTTPS 302転送だけを1回許可する。転送先は `/ckan/resources/{配布ID}/{ファイル名}` に限定し、元URLと同じIDとファイル名を要求する。バケットへの直接指定や再転送は許可しない。署名付きURLを記録せず、HTTPエラーは応答コードだけを記録する。各リクエストの前に1秒待ち、直列に取得する。複数の検索に現れる同一配布も順位ごとに計測する。取得済みバイト列をPyogrioへ渡すため、GDALのリモートアクセス経路は評価しない。

那須塩原市の公園検索では、既知の都市整備の2件に加え、[市の都市公園一覧](https://www.city.nasushiobara.tochigi.jp/soshikikarasagasu/hozen/koen/3543.html)の1〜10、21、22（括弧内の名称）、43、44番と照合する。「公園名」「名称」「Name」の順で列を選び、前後の空白を除く。全行の名称が一致し、全地物が空でない対象種別で市の矩形内に収まる場合だけ追加で一致とする。一部の名称だけが一致した場合は `partial_park_names` として保留し、`park_name_matches` に一致行数を残す。共有記録には属性値を保存しない。条件を変える場合は `policy` を更新する。

`python -m tests.evaluation.audit results/report.jsonl > results/audit.json` で通信せず再集計できる。週次・手動評価ではこの `audit.json` もArtifactに保存する。`coverage` は提供元・ホスト・形式・読込状態・理由別の延べ件数、`manual_review` は読込済み未判定の配布IDと根拠、`read_seconds` は待機を含む読込処理時間の合計。旧記録で許可外ホストと確認できない未読は unrecorded にする。

## GitHub Actionsでの定期評価

[Real data evaluation](../../.github/workflows/evaluation.yml) は毎週日曜04:17（日本時間）にデフォルトブランチで起動する。手動で実行する場合は Actions → Real data evaluation → Run workflow でブランチを選ぶ。通常のpush・PRでは起動しない。

ネイティブドライバーでレイヤー検査を行った後、全57検索を実行する。那須塩原市・JAXAに加え、上記の条件でG空間情報センターも読み込む。他の配布元の結果は未読として記録する。検索のステップは120分で打ち切る。提供元のエラーや個々の読込失敗は評価結果に含め、ワークフローの成功は測定処理の完了を示す。

実行画面のSummaryに全体・提供元別の数値を表示する。同一ブランチの前回成功時とシナリオ・検索条件・対象ホスト・採点条件が一致すれば差分も表示する。初回や前回の成果物が期限切れの場合は今回の値のみ。再実行時はその実行番号より前の成功分を参照する。

Artifact `evaluation` は30日保存する。通常は `summary.md` と `report.jsonl` を含み、中断時は書き込み済みの結果を可能な範囲で保存する。共有用の `--public` はパス、タイトル、列名を省く。配布ID、ホスト、検索条件、読み込み結果は残る。

## search.ckan.jp の形式未登録データの追加検索（手動検証）

```sh
uv run python -m tests.evaluation.format_probe --verify "人口 東京都" "森林 福岡県"
```

1引数を1検索として、地域名も含む本文をAdapterへ渡す。形式はPYOGRIO、上限は10配布。
形式集計で部分検索になったときだけ、同じ検索語で `fq=-res_format:[* TO *]` を指定して
形式の索引がないデータセットを調べる。追加分もページをまたぐ場合がある。
形式登録済みのCSVと形式欄が空のGeoJSONが同居するデータセットは追加検索から漏れ得る。
これは実験用の処理で、通常の検索動作には影響しない。

検索ごとにJSONを1行出力する。`initial_seconds` と `initial_calls` は追加検索前、
`seconds` と `calls` は追加検索を含む値。いずれも検証用の通信を含めない。
`--verify` では初回応答を再利用し、部分検索になった場合のみ通常のページ取得を続ける。
配布元、データセットID、配布ID、URLで上位候補の差分（`missing`、`extra`）と
順序を含む一致（`same_order`）を比較する。配布ファイルの内容は検査しない。
検索中の索引更新でも差が生じ得る。`error` または `verification_error` のある行は比較対象から除く。
