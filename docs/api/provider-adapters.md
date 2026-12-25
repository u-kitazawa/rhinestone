# Provider Adapter（提供元アダプター）

Provider Adapter は provider 固有の `Reference` と公式 API、またはリポジトリ管理の静的定義を解釈し、配信単位の `Resource` を作ります。
利用者はAdapter classを直接import・登録せず、`Provider.adapter_type`で選びます。

[API リファレンス](../api.md) · [Runtime Adapter](runtime-adapters.md)

実装チュートリアルは[Custom Adapter を作る](../custom-adapters.md)を参照してください。

初めてproviderを構成する場合は、先に[アプリケーションを構成する](../configuration.md)
を読んでください。HTTPを使うproviderはRhinestoneの組み込みtransportを使用します。各ページの
`Reference.parameters` は Adapter が検証する値であり、認証 secret 自体を入れる場所ではありません。

| アダプター | 種類 | API／配布元 |
| --- | --- | --- |
| [Direct](adapters/direct.md) | `direct` | 利用者が明示するResource |
| [Static](adapters/static.md) | `static` | リポジトリまたは利用者が管理する静的定義 |
| [e-Stat Statistics GIS](adapters/estat-gis.md) | `estat-gis` | 利用者が管理する明示的な配布物インデックス |
| [CKAN](adapters/ckan.md) | `ckan` | CKAN Action API |
| [G空間情報センター](adapters/geospatial-jp.md) | `geospatial-jp` | G空間情報センターのCKAN Action API |
| [DCAT](adapters/dcat.md) | `dcat` | DCAT RDF catalog |
| [基盤地図情報](adapters/gsi-fundamental.md) | `gsi-fundamental` | 基盤地図情報のローカルGML |
| [ODPT](adapters/odpt.md) | `odpt` | ODPT v4 |
| [OGC API Features](adapters/ogc-features.md) | `ogc-features` | OGC API Features 1.0 |
| [PLATEAU](adapters/plateau.md) | `plateau` | G 空間情報センター CKAN |
| [国土数値情報](adapters/ksj.md) | `ksj` | 公式ページから生成した同梱の配布一覧 |
| [国交DPF](adapters/mlit-dpf.md) | `mlit-dpf` | 国土交通データプラットフォーム GraphQL API |
| [横断CKAN検索](adapters/search-ckan-jp.md) | `search-ckan-jp` | search.ckan.jp Backend API |
| [STAC](adapters/stac.md) | `stac` | STAC API 1.0、静的STAC Catalog、組み込みJAXA GSMaPプレビュー |

Provider Adapter は `ProviderAdapterDefinition` として明示登録できます。Definition は
`adapter_type` と `(provider, context) -> adapter` factory から構成され、同じ Definition を
異なる Provider.id へ複数割り当てられます。Adapter は `load(reference) -> Resource` を実装し、
`search(query)` は任意です。検索を実装する場合、`SearchableProviderAdapter.search()`は
`tuple[Resource, ...] | ProviderSearchResults`を返します。後者はItem単位の
`SearchDiagnostic`をResourceと一緒に返すための型です。
Context には組み込み transport、読み取り専用の Credential /
Runtime Port、DestinationPolicy、共有Knowledge Adapterを取得する`knowledge` Portが含まれます。

1つの `Resource` は1つの配信URLと、対応する1つの `Reference` / `AccessPlan`だけを
表します。Datasetに複数のdistribution、STAC asset、download URLがある場合、Adapterは
それぞれを別Resourceへ展開します。`load(reference)`で複数候補が残る場合は
`AmbiguousResourceError`、0件なら`ResourceNotFoundError`とし、Core側で候補を選び直しません。
formatが不明な配信はURL suffixから推測せず、`access_plan=None`のResourceとして明示します。

Provider factory に渡される `ProviderAdapterContext` の通信境界は `context.transport` に一本化
されています。`context.transport.get_json()` / `get_text()` / `post_json()` は宛先認可と通信エラー分類を
Core 側で適用します。Credential の secret を URL、header、`Provider`、`Reference`、`Resource` に
保存せず、必要な論理名を `credential=` で指定してください。

内部で注入する`JsonTransport`はdecoded JSON valueを返す契約です。transport自身がJSONをdecodeする場合、decode失敗は`ProviderResponseError`へ正規化してください。任意の`ValueError`や`Exception`をこのエラーへ変換せず、プログラムエラーはそのまま伝播させます。

`search-ckan-jp` は検索専用のDiscovery Providerです。検索結果の `reference` は元のCKAN
配布物を表す `direct` Reference になるため、`search-ckan-jp` 自体を `Reference` で解決する
ことはできません。

`mlit-dpf` も検索専用です。明示的な `target_rules` で解決可能な既存Providerへ委譲し、委譲不能かつ
`DPF:downloadURLs` と `representations` が揃う場合だけ `direct` Resourceへfallbackします。
`target_rules` から `direct` または別の `mlit-dpf` Providerへ委譲する構成は拒否されます。
