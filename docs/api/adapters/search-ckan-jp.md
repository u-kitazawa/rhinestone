# SearchCkanJpAdapter（横断CKAN検索アダプター）

`SearchCkanJpAdapter` は search.ckan.jp Backend API を使って複数のCKANカタログを検索し、
元の配布物を解決する `Resource` を返します。

[Provider Adapter 一覧](../provider-adapters.md) · adapter type: `search-ckan-jp`

## 設定と検索

組み込みCatalogの `search-ckan-jp` Provider に検索先が定義されています。検索には
`text` が必須で、`area`、`format`、`limit` を指定できます。

### 本文と地域

本文は空白（全角空白も含む）で区切り、各語をリテラルとして検索します。
全ての語を明示的なANDで結び、同じ語の重複は除きます。
明示的な空文字・空白だけの本文は、共通の入力検証で通信前に
`ConfigValidationError` になります。本文未指定（`text=None`）で地域も指定しない場合は、
必要条件不足のdiagnosticを記録し、このProviderの検索をスキップします。
利用者が入力したSolr演算子・field指定・ワイルドカードは実行しません。

サービスが保証する `xckan_title` で、タイトル完全一致を8、部分一致を4の重みで
優先し、通常の全文検索も残します。重みはSolrへの相対指定であり、公開スコアや
全てのタイトル一致を全文一致より上に置く保証ではありません。全文検索の語の解析や
句読点の扱いは検索元の索引に依存します。例えば `C++` の記号をエスケープしても、
全文検索の解析で `C` に一致することがあります。類義語は追加しません。

`area` は既存の共通処理で正式区域名を本文へ追加します。Adapter内では、同梱の
行政区域一覧で一意な別名がある場合、`神奈川県横浜市` を `横浜市` として検索し、
都道府県名が省かれた候補も取得します。同名の `府中市` 等は都道府県名と
市区町村名の別条件に分け、他県の同名都市を単独条件で検索しません。
これは地理的範囲の照合ではありません。説明文でその地域に言及するだけの候補は
残り得ます。全国データに対象地域名が索引されていなければ検索できません。
市区町村・郡・区の表記揺れも一律には吸収しません。

### 形式、件数、並び順

`format` はBackend APIへ送らず、対象Resourceの宣言済み形式・MIME typeを照合します。
配布の `mimetype` が空文字または空白だけの場合は未指定として扱います。
宣言済みの形式があればその形式で照合し、同じDatasetのほかの配布も検索対象に残ります。
Datasetはサービスの関連度順を維持し、各グループ内で形式照合後のResourceを
Datasetごとに一つずつ巡回して返します。Dataset内では、地名を除いた検索語が
Resourceの宣言済み名称に多く一致するもの、次に説明文に多く一致するものを優先します。
同順位は元のResource順を保ち、名称・説明文の文字比較は大文字小文字を区別しません。一つのDatasetに多数のResourceがある場合も、
他のDatasetの候補を先に確認できます。Providerをまたぐ順位付けは行いません。

`limit` は形式照合・重複除去後のResource数です。有限の正の `limit` では、初回に
`min(100, max(10, limit))` Datasetを要求します。候補が不足した場合は、
応答の `count` と取得済みのDataset数に従い、`start` を進めて最大100件ずつ追加取得します。
例えば `use_format_facets=False, limit=10` で1,342件を最後まで調べる場合、検索元が要求どおりに返せば
初回10件、続いて100件ずつ13回、最後に32件の計15回です。

速度を優先し、有限の正の `limit` と `format` に加えて `use_format_facets=True` を指定すると、初回応答の
`facets.facet_fields.res_format` も確認します。初回に候補がなく、空でない有効な集計に
指定形式（別名やプリセットの展開先を含む）が一つもない場合は、残りの取得を省きます。
集計の欠落や不正な値を検出した場合は従来どおり続行します。

この場合、`results.diagnostics` に `reason="partial_search"`、
`detail="no_matching_format_facet"` を記録します。形式集計は全配布を網羅する保証がなく、
特にMIME typeだけで識別できる配布が後続ページにあると見落とす場合があります。
既定の `use_format_facets=False` では、候補が上限に達するか全ページを確認するまで検索します。
このオプションは他のProviderの検索や `limit=None` の取得範囲には影響しません。

追加取得したDatasetは応答ごとに初回の要求件数単位に区切り、各グループ内で
Resourceを巡回します。Discoveryの `provenance.query_parameters` は実際に送信した
`start` や `rows` を記録します。形式が合わない配布はURLの検証後、Resourceを組み立てる前に除外します。
`limit=None` では検索元の既定page（公式仕様は10 Dataset）だけを取得します。
`limit=0` では通信しません。元サイトが異なる同じResource IDは別候補として扱います。

```python
from rhinestone import FormatPreset, ProviderId, search

results = search(
    providers=[ProviderId.SEARCH_CKAN_JP],
    text="河川",
    area="神奈川県",
    format=(FormatPreset.PYOGRIO,),
    limit=10,
)
```

過去の実API観測と再検証方法は[Issueの引継ぎ記録](https://github.com/u-kitazawa/rhinestone/issues/213#issuecomment-6184506669)に
記載しています。観測時の件数・順位は現在の結果を保証せず、通信先のメタデータ、収集時期、索引によって検索結果は変わります。

このProviderはDiscovery専用です。検索結果の `reference` は元の配布URL、形式、media typeを持つ
`direct` の `Reference` であり、検索時に `AccessPlan` も生成されます。通常どおり `app.load(result)` または `resource.open(...)`
で利用できます。`Reference("search-ckan-jp", ...)` を直接解決することはできません。

検索結果には検索元の `metadata`、`raw_metadata`、`provenance` が保持されます。解決先が
`direct` の場合、これらは `Resource.discovery` に保存され、配布物側のmetadataやprovenance
とは分離されます。

## 対応範囲

- search.ckan.jpが返すpackage/resourceの識別情報と公式配布URLを利用します。
- resourceの形式またはMIME typeが明示されている結果だけを返します。
- HTMLの解析、配布URLの推測、検索結果からのprovider secretの取得は行いません。
- 検索結果に含まれる元カタログURLは出典として保持しますが、検索専用Providerから直接取得は行いません。
