# APIリファレンス

このページは、通常の利用で使う公開APIを説明します。初めて使う場合は先に[はじめに](getting-started.md)を読んでください。
用語は[用語と概念](concepts.md)、Adapterを追加する場合は[Provider Adapter](api/provider-adapters.md)と
[Runtime Adapter](api/runtime-adapters.md)を参照してください。

## `search()`（標準構成で検索する）

通常利用では、アプリケーションを初期化せず組み込みCatalogを検索できます。標準構成は
最初の呼び出し時に遅延生成され、`configure()`で作成した独立コンテキストから変更されません。

```python
import rhinestone as rs

results = rs.search(
    text="河川",
    providers=[rs.ProviderId.GEOSPATIAL_JP],
    limit=10,
)
resource = results[0]
```

`text`、`area`、`bbox`、`time`、`format`、`limit`、`providers`の意味と診断は`Rhinestone.search()`と同じです。
独自Provider、Credential、Provider依存ライブラリ、NetworkPolicy、Adapterが必要な場合は
`configure()`で独立したアプリケーションを作成します。

## `ProviderId`（組み込み提供元のID）

`ProviderId`は文字列enumです。IDEの補完で組み込みProviderを選べます。
`GEOSPATIAL_JP`、`PLATEAU`、`GSI`、`ODPT`、`MLIT_DPF`、`SEARCH_CKAN_JP`、
`JAXA_GSMAP_PREVIEW`、`JAXA_AW3D_PREVIEW`、`JAXA_HRLULC_PREVIEW`、
[`KSJ`](api/adapters/ksj.md)（国土数値情報）を提供します。
JAXAの3件は検証済みの低解像度・固定期間階層だけを有界探索するプレビューです。
対象期間とassetは[STAC設定](api/adapters/stac.md)を参照してください。
独自Providerは`Provider.id`の文字列で指定します。

`providers=[ProviderId.GEOSPATIAL_JP]`は検索前に対象を限定します。未選択Providerの
検索・通信は実行しません。`None`は構成済みProvider全体、`[]`は検索なしです。
未知または未構成のIDは`ConfigValidationError`になります。指定順や重複は結果順を変えず、
Catalog順で各Providerを1回だけ検索します。解決専用Providerは検索を行いません。

## `Catalog`（提供元の一覧）

データ提供元の設定をまとめた、変更されない一覧です。組み込みCatalogは`rhinestone.catalogs.BUILTIN`です。

```python
from rhinestone.catalogs import BUILTIN
```

## `Provider`（データ提供元）

Catalogからアプリケーションへ登録するデータ提供元です。

```python
from rhinestone import Provider

provider = Provider(
    id="my-stac",
    adapter_type="stac",
    settings={"endpoint": "https://stac.example/api"},
)
```

`settings`はMappingが必須で、省略時は空のMappingになります。`None`やlistなどの不正な型は
Provider作成時に`ConfigValidationError`となり、入力値をエラー文へ含めません。
Mapping内のネストした設定も不変化され、元のdict/listを変更してもProviderへ反映されません。

`adapter_type`と`settings`はProviderを構成する拡張向け情報です。secretやRuntimeは保持しません。
`Provider`は不変なので、設定を変更する場合は新しいProviderまたはCatalogを作成します。
`id`と`adapter_type`は空でない文字列が必須で、空白のみも受け付けません。
不正な型や空欄はProvider作成時に`ConfigValidationError`となり、入力値はエラー文へ含めません。
有効な識別子を自動でtrim・変換することはありません。

## `Reference`（配信対象の識別子）

`provider_id` は構成済みProviderのIDです。`dataset_identifier` と
`resource_identifier` はDatasetと配信単位を区別し、`parameters` はProvider固有の
非秘密JSON値を保持します。Runtimeやsecretは入れられません。

```python
from rhinestone import Reference

reference = Reference(
    "my-stac",
    parameters={
        "collection_id": "sentinel-2",
        "item_id": "scene-1",
        "asset_key": "visual",
    },
)
resource = app.load(reference)
```

## `configure()`（アプリケーションを作る）

Catalog、Provider依存ライブラリ、Credentialを組み合わせて`Rhinestone`アプリケーションを作ります。
Runtimeは`open()`で渡します。

```python
import os

from rhinestone import configure
from rhinestone.catalogs import BUILTIN

app = configure(
    catalog=BUILTIN,
    credentials={"odpt": lambda: os.environ["ODPT_CONSUMER_KEY"]},
    network_policy="credentialed",
)
```

| 引数 | 説明 |
| --- | --- |
| `catalog` | 利用するProviderのCatalog |
| `dependencies` | 検索・解決用のProvider依存ライブラリ実体または`RuntimeFactory`。open用Runtimeは`runtime=`へ渡す |
| `credentials` | 認証情報を取得するfactory |
| `network_policy` | 宛先制限。`none` または `credentialed`（既定） |
| `adapters` | `ProviderAdapterDefinition`／`RuntimeAdapterDefinition`／`KnowledgeAdapterDefinition` の iterable。組み込みは自動登録され、独自定義だけを指定する |
| `knowledge` | `area`／`identity`／`time`からadapter identityへの明示選択。未指定のarea/timeは組み込み、identityは未選択。登録だけでは既定を置き換えない |

独自構成が必要なコードでは`catalog`を使ってください。
Provider依存ライブラリの遅延読み込みには`RuntimeFactory(factory)`を指定します。Runtimeは`open(..., runtime=...)`で実体を渡します。

Provider の `settings` に `credential` を論理名として指定すると、CKAN、STAC、OGC
などの HTTP Provider へ Credential factory を遅延注入できます。secret 自体は
Provider、Catalog、Reference、Resource には保存されません。`credentialed` では、factory の
評価前に Catalog 由来の endpoint へ送信できることを検証します。

## `Rhinestone.search()`（データを検索する）

Catalogに構成されたProvider内の配信単位のResourceを検索し、Provider別のSearchResultsを返します。Provider自体を発見するAPIではありません。

```python
results = app.search(text="河川", limit=10)
result = results[0]
```

`text`、`area`、`bbox`、`time`、`format`、`limit`、`providers`、`use_format_facets`をキーワードで指定できます。`area`は行政区域名・別名・コードを受け取り、area対応Providerには正式区域名を直接渡します。それ以外ではbbox対応ProviderにCRS84 bbox、明示的なtext fallbackを持つProviderに正式区域名として投影されます。`area`と`bbox`は同時指定できず、未知区域はProvider呼び出し前に`area_resolution_failed` diagnosticになります。`SearchQuery`を直接渡す場合は
`rhinestone.models`からimportします。

search.ckan.jp の形式指定検索で速度を優先する場合は `use_format_facets=True` を指定できます。
`results.diagnostics` に `reason="partial_search"` があれば、未確認の配布が残っています。
既定値は `False` です。形式集計による打ち切りを行わず、MIME typeのみで判別できる配布も検索します。
詳細は[横断CKAN検索](api/adapters/search-ckan-jp.md)を参照してください。

`format`は`Format`または`FormatPreset`の空でないtupleで指定し、複数値はOR条件です。
文字列やlistは`ConfigValidationError`になります。`limit`はProviderごとの上限であり、
横断検索全体の上限ではありません。既定の`None`は全件取得を保証しません。
具体的な適用段階とpage制限は[検索能力の対照表](search-capabilities.md)を参照してください。

位置引数`query`には`SearchQuery`または検索文字列を渡せます。`query`とキーワード検索条件の
併用は`TypeError`になります。この呼び出し契約はトップレベルの`search()`と共通です。
`query`に`SearchQuery`・文字列・`None`以外の値を渡すと、Providerへの通信前に
`ConfigValidationError`になります。不正な値の属性や文字列表現は検証に使いません。
明示的な空文字・空白だけの検索文字列は`ConfigValidationError`になります。検索語を指定せず
Provider固有の全件検索を使う場合は、`text=None`または`SearchQuery()`を指定します。
`time`の両端を指定する場合、timezone-awareとnaiveは混在できず、開始日時は終了日時以前で
なければなりません。不正な時間範囲はProviderへの通信前に`ConfigValidationError`になります。
`bbox`の4座標には有限値を指定します。NaNや正負の無限値はProviderへの通信前に
`ConfigValidationError`になります。

`SearchResults`のiterationと整数indexingは、構成したProvider順にgroupを連結し、
各Provider内の順序を保持します。このsequenceは決定的な走査用であり、Providerを
横断した関連度rankingではありません。Provider固有のrankingを扱う場合は
`results.items()`または`results["provider-id"]`でgroupごとに参照します。

## 検索結果のResource

検索は配信単位の`Resource`を返します。Datasetに複数の配信がある場合は別々の
Resourceになります。通常は`app.open(resource, library, runtime=...)`、または
検索コンテキストが付いた`resource.open(library, runtime=...)`を使います。

`title`、`description`、`formats`、`reference`、`metadata`、`provenance`を参照できます。
発見側の情報は`discovery`に保存され、配信対象の`reference`やtarget metadataと区別されます。
形式不明や問い合わせが必要な対象は`access_plan=None`です。`open()`はReferenceを
loadしてから実行し、計画を作れない場合は`RuntimeAdapterUnavailableError`になります。
URIの拡張子から形式を推測しません。

Provider障害、未対応条件、認証不足などは`SearchResults.diagnostics`で確認できます。

## `SearchResults`（提供元別の検索結果）

整数index・iterationはProvider順の結果列、sliceは`tuple[Resource, ...]`、文字列indexは
該当Providerの結果tupleを返します。`keys()`、`values()`、`items()`、`get()`で
Provider別に参照できます。条件の診断は`diagnostics`、実行したProviderの
`source_id`・`elapsed_ms`・`result_count`は`executions`で確認できます。
結果が空でも、Provider障害などの理由を診断から調べられます。

## `Rhinestone.load()`（直接参照を読み込む）

`Reference`または計画がまだない`Resource`を読み込みます。既にAccessPlanを持つResourceは
Providerへ再問い合わせせず、現在のアプリケーションへbindします。発見側の情報は保持します。

`load()`の値は`Reference`または`Resource`、`app.open()`の値は`Reference`、`Resource`、
`AccessPlan`である必要があります。それ以外の型は、入力値の属性や文字列表現を参照せず、
Providerへの通信やRuntime実行の前に`ConfigValidationError`になります。

```python
resource = app.load(reference)
```

## `Resource`（利用するデータ）

`uri`、`format`、`media_type`、`metadata`、`provenance`、`reference`、`access_plan`、
`discovery`を持つ不変の値です。1つのResourceは1つの配信対象を表します。

```python
data = resource.open("rasterio", runtime=rasterio)
```

### Portable Resource

`Resource.to_dict()`は`rhinestone.resource` schema version 3のJSON-safeな値を返します。
`Resource.from_dict()`の復元値はdetachedです。`app.open(resource, ...)`で実行するか、
`app.bind(resource)`でコンテキストを付けます。secret、Runtime、openerは転送しません。
`app.bind()`の引数は`Resource`です。それ以外の型は、入力値の属性や文字列表現を
参照せず`ConfigValidationError`になります。
未知のschema/versionやJSON-safeでない値は`ConfigValidationError`になります。

## `Rhinestone.plan()`（転送用の実行契約を取得する）

通常のopenでは明示的なplan取得は不要です。実行を別プロセスへ移す場合は次を使います。

```python
from rhinestone import AccessPlan

plan = app.plan(resource)
payload = plan.to_dict()
received = AccessPlan.from_dict(payload)
data = receiving_app.open(received, "pyogrio", runtime=pyogrio)
```

`AccessPlan`は単一の値型で、`kind`（`file`、`remote-dataset`、`service-query`）、
`uri`、`format`、`media_type`、`options`、`provider`、`service`、論理credential参照を保持します。
ZIP、entry point、encodingもoptionsに含まれます。secretやRuntimeは入れられません。
受信側はProviderへ問い合わせず、実行前にURIやtile URLを自身のDestinationPolicyで再認可し、
論理credential参照を自身のfactoryから解決します。

`library`は必須です。外部Runtimeは`runtime=`へ実体を渡します。非互換・不足の場合は
`RuntimeAdapterUnavailableError`になり、自動で別Runtimeへ切り替えません。
`json-service`はCoreのRuntimeを使うため`runtime=`を省略します。

## `Format` / `FormatPreset`（検索形式）

```python
from rhinestone import Format, FormatPreset

results = app.search(text="河川", format=(Format.GEOJSON, Format.GPKG))
vectors = app.search(text="河川", format=(FormatPreset.PYOGRIO,), limit=10)
```

`Format`は共通の形式名を表すEnumです。形式不明には`Format.UNKNOWN`を明示します。
`FormatPreset.PYOGRIO`は`SHAPEFILE`、`GEOJSON`、`GPKG`、`FLATGEOBUF`、`GML`、
`KML`、`CITYGML`の集合へ展開されます。Presetは検索候補集合であり、解決やRuntimeの
open成功を保証しません。検索時に形式が設定されないProviderを含む制限は
[検索能力の対照表](search-capabilities.md)の「形式検索の適用段階」を参照してください。

## エラー処理

期待される失敗は`rhinestone.errors`の型で分類されます。通常は次のように、原因に応じて
利用者へ案内したり再試行したりします。

```python
from rhinestone import Reference
from rhinestone.errors import (
    AmbiguousResourceError,
    ProviderMetadataError,
    ResourceNotFoundError,
)

reference = Reference(
    "my-stac",
    parameters={
        "collection_id": "sentinel-2",
        "item_id": "scene-1",
        "asset_key": "visual",
    },
)

try:
    resource = app.load(reference)
except ResourceNotFoundError:
    print("selection did not match a resource; check provider identifiers")
except AmbiguousResourceError:
    print("more than one resource matched; add an explicit selector")
except ProviderMetadataError:
    print("provider metadata was unavailable; retry or inspect the endpoint")
```

主な分類は次のとおりです。

- `ConfigValidationError`: Reference、検索条件、Catalog、Adapter定義の入力不正
- `UnsupportedProviderError`: 未構成のProvider ID
- `ProviderMetadataError` / `ProviderResponseError`: 通信・Provider応答の失敗
- `ResourceNotFoundError` / `AmbiguousResourceError`: Resource選択の失敗
- `UnsupportedAccessError`: formatまたはAccessPlanが未対応・不明
- `RuntimeAdapterUnavailableError` / `DependencyUnavailableError`: Runtime不足または非互換
- `ResourceAccessError` / `DestinationNotAllowedError`: 実データアクセスまたは宛先制限の失敗
- `CredentialUnavailableError` / `CredentialLoadError`: 論理Credentialの設定・factory失敗

例外メッセージには、原因を調べるためのフィールド名、Provider ID、Adapter名、候補数などが
含まれます。Credentialのsecret、raw payload、過長なレスポンスは含まれません。Providerの
検索障害はProvider単位で`SearchResults.diagnostics`へ隔離されますが、予期しないプログラム
エラーは握りつぶされません。

## 拡張・Adapter向けAPI

通常利用のトップレベルAPIは、`search`、`configure`、`Rhinestone`、`Catalog`、`Provider`、
`ProviderId`、`Reference`、`AccessPlan`、`Format`、`FormatPreset`、`SearchResults`、`Resource`です。
旧`Config`、`Result`、`Source`、`ResourceCandidate`、`resolve`の互換aliasは提供しません。

- `rhinestone.models`: `Metadata`、`Provenance`、`DiscoveryRecord`、`SearchQuery`、`SearchDiagnostic`、`RuntimeFactory`など
- `rhinestone.adapters.contracts`: Adapter Definition、Context、Factory、Protocol
- `rhinestone.adapters.knowledge`: Knowledge AdapterのDefinition、Context、Registry、型
- `rhinestone.security`: `DestinationPolicy`と宛先ルール
- `rhinestone.representations`: format定義と正規化関数

各サブモジュールの`__all__`が、その拡張surfaceの公開名を示します。Adapterの登録方法は
[Custom Adapterを作る](custom-adapters.md)を参照してください。

## 形式名の共通定義

Provider Adapter 間で共有する format 名と media type 対応は
`rhinestone.representations` から利用できます。

```python
from rhinestone.representations import canonical_format, format_from_media_type

assert canonical_format("GeoPackage") == "gpkg"
assert format_from_media_type("image/tiff") == "geotiff"
```

format の alias と既知の media type だけを正規化し、URL の拡張子から format は推測しません。
`FORMAT_ALIASES`、`MEDIA_TYPE_FORMATS`、`FORMAT_CATEGORIES` は共有定義です。
Runtime Adapter がどの format を実行できるかは、各 Adapter の capability として管理されます。

## `Rhinestone.open()`（データを開く）

`Resource`、直接指定の`Reference`、または単独の`AccessPlan`を渡せます。
Resource/Referenceは必要に応じてloadしてから開き、AccessPlanはProviderへ再問い合わせせず実行します。

```python
data = app.open(result, "rasterio", runtime=rasterio)
```

`library`には空でないRuntime Adapter名の文字列を明示します。`None`、文字列以外、
空文字、空白のみの値は、load・認可・Runtime実行の前に`ConfigValidationError`になります。
`None`によるAdapterの自動選択は行いません。この入力契約は`Resource.open()`でも共通です。
非空の未登録名・非互換名は`RuntimeAdapterUnavailableError`になり、別のAdapterへ
自動で切り替えません。

## `Runtime`（外部ライブラリ）

GDAL、Rasterio、pyogrio、RDFLibなど、利用者が所有する外部実行環境です。RDFLibはDCATの検索・解決時に、GDAL、Rasterio、pyogrioは`Resource.open()`時に必要になります。HTTP JSON、HTTP text、JSON serviceは組み込みRuntimeを使用します。インストール例と検証済み範囲は[Runtimeの導入ガイド](runtimes.md)を参照してください。

```python
from rhinestone.models import RuntimeFactory
```

## 高度なモデル

検索条件や診断、メタデータ、RuntimeFactoryなどは`rhinestone.models`から利用できます。
