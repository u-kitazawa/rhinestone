# コマンドラインで使う

Rhinestoneをインストールすると`rhinestone`コマンドが使えます。`python -m rhinestone`でも
同じです。組み込みCatalogだけを対象にします。GDALなどの外部ライブラリは、ベクターと
ラスターのプレビューでだけ使います。

```console
python -m pip install "rhinestone @ git+https://github.com/u-kitazawa/rhinestone.git@develop"
rhinestone --help
```

## 検索する

```console
rhinestone search 公園 --area 栃木県 --provider search-ckan-jp --format geojson
```

| 引数 | 内容 |
| --- | --- |
| `text`（位置引数） | 検索語。空白を含む場合は引用符で囲みます |
| `--area` | 行政区域の名称またはコード |
| `--bbox WEST SOUTH EAST NORTH` | 経緯度の範囲。`--area`とは併用できません |
| `--format` | 形式。`pyogrio`も指定できます。複数回指定するとOR条件です |
| `--provider` | 提供元ID。複数回指定できます。省略すると全提供元を検索します |
| `--limit` | 提供元ごとの最大件数。既定は5です |
| `--json` | Resourceと診断をJSONで出力します |

提供元IDは`rhinestone providers`で一覧できます。

通常の出力では、結果を標準出力へ、[検索診断](search.md)を標準エラーへ書きます。
条件の意味は[データを検索する](search.md)と同じです。

## AccessPlanを取り出す

検索結果を保存し、番号を指定してAccessPlanをJSONで出力します。

```console
rhinestone search 公園 --provider search-ckan-jp --json > results.json
rhinestone plan results.json --number 1 > access-plan.json
```

番号は`results`配列の1始まりの位置です。`Resource.to_dict()`で作ったJSONもそのまま渡せ、
`-`を指定すると標準入力から読みます。検索時点でAccessPlanが未確定のResourceは、
提供元へ問い合わせて解決します。

取り出したAccessPlanはPythonの`AccessPlan.from_dict()`で復元して開けます。
[Resourceを解決して開く](resolve-and-open.md)を参照してください。

## データを確認する

```console
rhinestone preview results.json --number 1 --rows 10
```

| 形式 | 表示内容 | 必要なもの |
| --- | --- | --- |
| CSV・TSV | 見出しと先頭の行（先頭256KiBまで取得） | なし |
| JSON | 先頭の行（先頭256KiBまで取得） | なし |
| GeoJSON・Shapefileなどのベクター | 地物数、CRS、先頭の地物 | `pyogrio`と`geopandas` |
| GeoTIFF・COG | サイズ、バンド数、CRS、範囲 | `rasterio` |

`pyogrio`はベクターデータ全体を読み込みます。中身の形式が分からないZIPはプレビューできません。

## ダウンロードする

```console
rhinestone download results.json --number 1 -o parks.geojson
```

`-o`を省略するとURLのファイル名で保存します。既存のファイルは`--force`がなければ
上書きしません。ZIPは展開せずに保存します。配布元がHTMLページ（メンテナンス画面など）を
返した場合は保存せずに失敗します。認証が必要な配布、タイル、WMSなどの
サービスは対象外です。配布元の利用条件を確認してください。

## APIキーを指定する

`RHINESTONE_CREDENTIAL_`に続けて認証情報名を大文字にした環境変数へ設定します。
`-`は`_`にします。コマンドの引数には指定しません。

```console
export RHINESTONE_CREDENTIAL_MLIT_DPF="..."   # mlit-dpf
export RHINESTONE_CREDENTIAL_ODPT="..."       # odpt
```

PowerShellでは`$env:RHINESTONE_CREDENTIAL_MLIT_DPF = "..."`と指定します。

## 終了コード

| 値 | 意味 |
| --- | --- |
| 0 | 成功。検索結果が0件の場合や、一部の提供元が失敗した場合も含みます |
| 1 | 入力の誤り、AccessPlanを作れない場合、データを取得できない場合 |
| 2 | 引数の指定誤り |
