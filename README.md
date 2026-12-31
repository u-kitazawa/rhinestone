# Rhinestone

Rhinestoneは、日本の公的・地理空間データを探し、使えるデータの場所と形式を確定し、GDALやRasterioなどの既存ライブラリへ渡すPythonライブラリです。

```python
results = search(text="公園", providers=[ProviderId.SEARCH_CKAN_JP],
                 format=(FormatPreset.PYOGRIO,), limit=3)
resource = next(r for r in results if r.uri == SELECTED_URI)
frame = resource.open("pyogrio", runtime=pyogrio)
```

実行例では那須塩原市の公園10地点を読み込めます。
[Showcase](showcase/README.md)で、依存の準備・候補一覧・URIの明示選択から試せます。
[01 DiscoverをColabで開く](https://colab.research.google.com/github/u-kitazawa/rhinestone/blob/develop/showcase/01_discover.ipynb) ·
[05 RasterをColabで開く](https://colab.research.google.com/github/u-kitazawa/rhinestone/blob/develop/showcase/05_open_raster.ipynb)
JSONだけを別Notebookへ渡す例と、組み込みJAXA Providerから降水量・標高・土地被覆を選んで縮小表示する例もあります。

![那須塩原市の公園10地点の実行結果](showcase/assets/parks.svg)

出典：那須塩原市「公園 都市整備施設」、CC BY 2.1 JP。名称・位置の抽出と表示用座標変換をしています。
2016年更新の参考データです。[配布元・利用条件・検証範囲](showcase/README.md#データと再現性)を参照してください。

まずは次の流れだけ覚えれば使い始められます。

```text
search -> Resource -> open
```

検索結果を選び、開くまでの最小例は[はじめに](docs/getting-started.md)にあります。
実際の公園データの地図と、JSONだけを別Notebookへ渡す体験は
[Showcase](showcase/README.md)のDiscover → Open → Portableから試せます。

## コマンドライン

インストールすると`rhinestone`コマンドで検索とAccessPlanの取り出しができます。

```console
rhinestone search 公園 --provider search-ckan-jp --format geojson
```

詳しくは[コマンドラインで使う](docs/cli.md)を参照してください。

## Web Playground

Colabなしでブラウザから検索とResource・AccessPlan確認を試せる
[Streamlit Playground](playground/README.md)を用意しています。

## できること

Rhinestoneは、次のような利用者を対象にしています。

- 日本の行政・公的オープンデータをPythonから探したい利用者
- GIS・リモートセンシングの研究者
- 公的データを扱うデータエンジニア・データ基盤開発者
- Rasterio、GDAL、pyogrioなどへ渡す前のProvider固有処理を共通化したい利用者

Rhinestoneは、データ提供元の検索方法や配布形式の違いを吸収し、利用するデータを`Resource`として確定します。実際のGIS処理やデータ解析は既存の専門ライブラリへ委譲します。

## しないこと

RhinestoneはGIS処理ライブラリやワークフローエンジンではありません。次の用途には、そのまま利用できないか、追加の検討が必要です。

- GISの空間演算・形式変換・解析そのもの
- ETLやワークフローの実行基盤
- 外部ライブラリやProvider固有の制約を完全に隠すこと
- 0.1.x時点で公開APIの長期固定を前提とする本番システム

対応する提供元、形式、外部ライブラリは[対応状況](docs/compatibility.md)を参照してください。RhinestoneはAlpha版のため、公開APIは今後変更される可能性があります。

## インストール

```console
python -m pip install rhinestone
```

PyPIは公開済み版です。`develop`のREADMEとドキュメントは次回リリース候補を説明するため、
ここにある最新APIを試す場合は同じブランチをインストールしてください。

```console
python -m pip install "rhinestone @ git+https://github.com/u-kitazawa/rhinestone.git@develop"
```

再現可能な環境では`develop`をコミットSHAへ置き換えます。公開済み版は対応する
リリースタグのドキュメントを参照してください。

## 基本的な使い方

```python
import rhinestone as rs

results = rs.search(text="河川")
resource = results[0]

print(resource.uri)
print(resource.metadata)
```

`rs.search()`は組み込みの提供元から配信単位の`Resource`を返します。`resource.open(library, runtime=...)`で開けます。
複数の提供元を使う場合、結果の順番は設定した順番であり、提供元をまたいだ関連度順ではありません。詳細は[検索結果の順序](docs/search.md#結果の順序)を参照してください。

形式を限定する場合は`rs.search(text="河川", format=(rs.FormatPreset.PYOGRIO,))`のように
指定します。対応形式と取得範囲は[検索能力の対照表](docs/search-capabilities.md)を参照してください。

検索を使わず、既知のProviderを選んで構成することもできます。

```python
from rhinestone import Catalog, Provider, configure

catalog = Catalog(
    (
        Provider(
            id="my-stac",
            adapter_type="stac",
            settings={"endpoint": "https://stac.example/api"},
        ),
    )
)
app = configure(catalog=catalog)
```

## 外部ライブラリと認証情報

GDAL、Rasterio、pyogrio、RDFLibなど、データを開いたり解釈したりする外部ライブラリは利用者が用意します。API keyやtokenは設定値に直接書かず、認証情報として分離します。

```python
import os

from rhinestone import configure
from rhinestone.catalogs import BUILTIN

app = configure(
    catalog=BUILTIN,
    credentials={"odpt": lambda: os.environ["ODPT_CONSUMER_KEY"]},
)
```

HTTP通信はRhinestoneに組み込まれています。

## APIの段階

通常は`search()`でResourceを取得し、`open()`で利用者のRuntimeへ渡します。
独自Providerや認証を使う場合は`configure()`でアプリケーションを構成します。
既知の対象は`app.load(Reference(...))`、別プロセスへ実行契約を渡す場合は
`app.plan(resource)`と`AccessPlan.to_dict()` / `from_dict()`を使います。

外部のProvider／Runtime／Knowledge Adapterは、通常のpip/uvでパッケージをインストールし、
Python標準Entry Pointsから利用できます。拡張側のDefinition・Context・公開契約と選択方法は
[Custom Adapterを作る](docs/custom-adapters.md)を参照してください。

## 次に読む

- [実行済みNotebook（Showcase）](showcase/README.md)
- [ドキュメント入口](docs/index.md)
- [はじめに](docs/getting-started.md)
- [アプリケーションを構成する](docs/configuration.md)
- [APIリファレンス](docs/api.md)
- [対応状況](docs/compatibility.md)
- [外部ライブラリの導入](docs/runtimes.md)

## 開発環境

```console
uv sync --dev
bash scripts/check.sh
```

MIT Licenseです。
