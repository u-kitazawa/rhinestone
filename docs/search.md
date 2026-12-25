# データを検索する

`app.search()`は構成済みProviderを横断して、配信単位のResourceを返します。検索したProviderと、Resourceの`reference`が示すProviderは同一である必要はありません。

## 検索するProviderを選ぶ

```python
from rhinestone import FormatPreset, ProviderId, search

results = search(
    text="河川",
    providers=[ProviderId.GEOSPATIAL_JP],
    format=(FormatPreset.PYOGRIO,),
    limit=20,
)
resource = results[0]
```

`providers`は結果の後処理ではなく、検索前の対象選択です。未選択Providerの検索や通信、
そのProviderに関するdiagnostics / executionsは生成しません。対象順はCatalog順を維持し、
重複指定は1回として扱います。指定配列はSearchQuery内で不変のtupleへコピーします。
`providers=None`は全体、`providers=[]`は検索なしです。空配列ならareaの解決も実行しません。
未知または未構成のIDは通信前に`ConfigValidationError`になります。

`app.search()`と`SearchQuery(providers=[...])`でも同じ指定が使えます。
Provider選択はProvider固有の検索条件ではないため、Adapterへ投影するQueryには含めません。

## 文字列と検索パラメータ

```python
results = app.search(text="人口", limit=10)
```

`text`、`area`、`bbox`、`time`、`format`、`limit`、`providers`、`use_format_facets`をキーワードで指定できます。高度な用途では`SearchQuery`を渡すこともできます。

search.ckan.jp の形式指定検索で速度を優先する場合は `use_format_facets=True` を指定できます。
`results.diagnostics` に `reason="partial_search"` があれば、未確認の配布が残っています。
既定値は `False` です。形式集計による打ち切りを行わず、MIME typeのみで判別できる配布も検索します。
詳細は[横断CKAN検索](api/adapters/search-ckan-jp.md)を参照してください。

- `providers`: `ProviderId` enumまたは独自Provider ID文字列の配列（list / tuple）
- `text`: 空白だけではない`str`、または未指定を表す`None`
- `area`: 行政区域の正式名、別名、または全国地方公共団体コード
- `limit`: `bool`を除く0以上の整数または`None`（ProviderごとのResource上限）
- `bbox`: CRS84の経緯度を`(west, south, east, north)`で指定する有限の数値4要素のtuple。
  経度は`[-180, 180]`、緯度は`[-90, 90]`、`south <= north`が必要
- `time`: `datetime`または`None`を2要素で保持するtuple。両端を指定する場合は
  timezone-aware同士またはnaive同士とし、開始日時を終了日時以前にする
- `format`: `Format`または`FormatPreset`を1つ以上保持するtuple（OR条件）

不正な値はProviderへリクエストする前に`ConfigValidationError`になります。明示的な空文字・
空白だけの`text`は不正入力であり、全件検索へ変換しません。検索語を指定しない全件検索は
`text=None`または`SearchQuery()`で表します。`area`と`bbox`は同時に指定できません。
`west > east`は日付変更線をまたぐ範囲を表し、共通の検索条件では受け入れます。
例えば`(170, -10, -170, 10)`を指定できます。対応しないProvider（MLIT DPF）は
`ConfigValidationError`で拒否し、座標の並べ替えや暗黙の範囲分割は行いません。
境界値と幅・高さが0の範囲も受け入れます。範囲外の値を補正・正規化しません。

Provider応答内の一部Resourceだけが不正な場合、可能な範囲でそのResourceを除外し、
`reason="item_skipped"`のdiagnosticを残します。例えばsearch.ckan.jpが資格情報を埋め込んだ
Resource URLを返した場合、該当Resourceだけを`detail="invalid_resource_url"`として隔離し、
同じ応答内の正常Resourceは保持します。MLIT DPFでも識別子、metadata、download URLなどが
不正なレコードを`detail="invalid_record"`として隔離し、正常レコードの処理と後続ページの
取得を継続します。

CKAN、G空間、PLATEAU、search.ckan.jpの検索では、`resources`配列に混在する
null・文字列などの非object値を`detail="invalid_resource"`として除外し、正常な配布の
結果順・metadata・来歴を保持します。除外した非object値は正常な配布が返すraw metadataや
来歴にも残しません。`resources`自体がnullや数値などの不正な型の場合は
Provider全体の応答エラーです。既存の単一object形式の受け入れは維持します。
Dataset/package配列内の非object値も`detail="invalid_dataset"`で除外します。
次ページの位置は除外前の受信Dataset件数で進め、正常な配布がないDatasetでも探索を継続します。
空の配布配列は正常0件、不正な配布要素だけの配列は項目除外の診断付きとして区別します。

`limit`はDatasetや検索応答Itemの件数ではなく、展開後のResource件数を数えます。例えば
1つのSTAC Itemにdata assetが3件あれば3 Resource、1つのDCAT distributionにdownload URLが
2件あれば2 Resourceです。Adapterは配信識別子で安定順序を作り、その順で上限まで返します。
format filterも配信単位で適用されるため、同じDatasetの別形式を一緒に採用・除外しません。

```python
results = app.search(text="河川", area="神奈川県", limit=10)
```

`area`は検索前に組み込みKnowledge Adapterが正式区域名とCRS84のbboxへ解決します。
`area`対応Providerには正式区域名をそのまま渡します。組み込みG空間情報センターはこの経路で
地域条件を独立して扱います。bbox対応Providerには
そのbboxを渡し、通常のCKAN、PLATEAU、DCAT、search.ckan.jp、Staticのように明示的なtext
fallbackを持つProviderでは正式区域名を`text`へ追加します。それ以外では`area`を
`unsupported` diagnosticとして残すため、地理条件が無言で失われることはありません。

区域スナップショットは47都道府県と1,918件の市区町村・特別区・政令指定都市の区／市を収録します。
`src/rhinestone/adapters/knowledge/japan_administrative_areas.json`に保存し、
2025年1月1日時点の国土交通省「国土数値情報（行政区域データ）」を共同通信社が加工した
都道府県別境界データからbboxを算出しています（出典：国土交通省、加工：共同通信社、
bbox算出：Rhinestone）。原本の形状を直接集計したものではなく、加工過程で小島などが
省略された地域は検索範囲に含まれない場合があります。厳密な行政界全体を必要とする用途には
利用しないでください。所属未定地7件は市区町村として登録していません。
政令指定都市20市の市全体のbboxは区のbboxの和集合です。

市区町村は正式名（例：`神奈川県横浜市`）または5桁コードで指定できます。
短い地名が複数の区域に一致する場合は、正式名またはコードを指定してください。
曖昧一致や外部geocoderは使用しません。
未知の区域はProviderへアクセスせず、全Providerに
`reason="area_resolution_failed"`を返します。

CKANに`ckanext-spatial`の`spatial_query`が導入されていることを確認できた場合だけ、
次のようにbbox検索を有効化できます。CKANサイトに拡張がない場合、`ext_bbox`が無視
される可能性があるため既定は無効です。

```python
from rhinestone.catalogs import Catalog
from rhinestone import Provider, configure

app = configure(
    catalog=Catalog(
        (
            Provider(
                "spatial-catalog",
                "ckan",
                {
                    "endpoint": "https://example.org",
                    "spatial_search": True,
                },
            ),
        )
    )
)
results = app.search(text="河川", area="神奈川県")
```

有効時は`area`をbboxへ解決し、`package_search`の`ext_bbox=west,south,east,north`
に送ります。明示した`text`も`q`へ渡します。bboxは区域の矩形範囲であり、
行政区域ポリゴンとの厳密な一致ではありません。

`text` は provider 固有の検索構文を増やさない単一の文字列です。Static、DCAT、e-Stat GIS
のローカル照合では、空白区切りの各語が identifier、title、description などの検索対象に
すべて含まれる場合だけ一致します（大文字・小文字は区別しません）。汎用CKANと
MLIT DPF は文字列を公式 API へそのまま渡すため、AND、完全一致、部分一致の意味は各 API の
仕様に従います。STAC と OGC API Features は現在 `text` を受け取りません。

G空間情報センターの専用Adapterでは、本文の空白区切りの各語をタイトル全体（title_string）・タグで
部分一致検索し、語同士を明示的ANDで結びます。「川」は「河川」にも一致します。通常検索で形式照合後の件数が不足する場合には、
Dataset説明・配布説明を対象に加え、通常一致を除外する補完検索を行います（`limit=None` は両方の先頭page）。
通常結果を優先し、補完経路は `provenance.query_parameters` で区別できます。補完結果は内容確認済みではありません。
有限の `limit`・単一語・地域指定では、補完地域条件を一つにまとめ、全Datasetが先頭pageに収まる場合に応答を再利用します。
各検索経路ではAPI側のarea・tags条件で、指定地域から含有する
都道府県・地方・全国へ段階的に検索します。各段階で本文＋地域名のAPI検索も併用し、
返されたarea・タグで地域一致を照合します。地域無指定の通常検索を混ぜません。
地域metadataによる優先順とDatasetを巡回するResource展開は、このProvider内に限定します。
取得範囲とライブ検証の
制限は[G空間情報センター](api/adapters/geospatial-jp.md)を参照してください。

形式はcanonical vocabularyの`Format`またはRuntime向け集合の`FormatPreset`で検索できます。
複数指定はOR条件です。Providerが形式検索を宣言する場合は条件を渡し、それ以外は明示された
候補形式をRhinestoneが検索後に絞り込みます。post-filter時の`limit`は絞り込み後に適用します。
URI suffixから形式を推測しません。形式不明の結果を含めるには`Format.UNKNOWN`を明示します。
ただし、CKAN系のAdapter内照合では、`XLSX`のような非空の未登録形式は
`Format.UNKNOWN`に一致しません。取得する場合は`format`を省略し、`resource.formats`を
確認してください。Coordinatorによる照合との違いは
[検索能力の対照表](search-capabilities.md)に記載しています。

```python
from rhinestone import Format, FormatPreset

vectors = app.search(format=(FormatPreset.PYOGRIO,), limit=10)
files = app.search(format=(Format.GEOJSON, Format.CSV))
unknown = app.search(format=(Format.UNKNOWN,))
```

Presetは検索候補集合であり、Runtimeでのopen成功を保証しません。最終判定は解決後のRuntime
Adapterが行います。collection、asset、provider固有の詳細検索は共通引数にしていません。

Coordinatorによる絞り込みは`Resource.formats`だけを照合し、raw metadataやURIから形式を
補完しません。`limit=None`で取得したProviderの既定範囲を絞るため、指定件数に達するまで
追加pageを取得するとは限りません。CKAN系はAdapter内で形式を照合し、件数が足りなければ
次のpackage pageを取得します。検索時に形式を設定しないProviderもあります。
詳細は[検索能力の対照表](search-capabilities.md)の「形式検索の適用段階」を参照してください。

`search-ckan-jp` は本文をエスケープした語の明示的ANDに変換し、検索元が保証する
タイトルfieldの完全一致・部分一致を優先しながら全文検索を残します。既存のarea本文fallbackで
追加された正式市町村名は、行政区域一覧で一意な別名ならその名前を用い、同名都市では
都道府県と市名を両方保持します。地理的範囲の一致を保証するものではありません。

形式照合後のResourceはDataset内で名称・説明文の検索語一致を優先し、page内の
Datasetを一つずつ巡回します。`limit` は重複除去後のResource数です。
有限limitでは10〜100 Dataset/pageを要求し、単純に `rows=limit` とはしません。
検索語の解釈、表記と取得範囲の制約は[横断CKAN検索](api/adapters/search-ckan-jp.md)を参照してください。


CKAN と search.ckan.jp は `limit` を Resource 数として満たすまで package 検索を次ページへ
進めます。最初の package ページに実行可能な Resource がない場合でも、応答の `count` が
あれば `start` を使って後続ページを取得します。`limit=None` は provider の既定 page だけを
取得し、全件走査を暗黙には行いません。

`mlit-dpf` は `text`、`area`、`bbox`、`format`、`limit` に対応します。
地域は行政コードで検索し、本文はDPFのフレーズ検索を優先して通常検索で補います。
解決可能なcatalog / datasetを検索前に絞り、形式照合後の必要件数までページングします。明示的なtarget ruleが成立する結果は
CKAN、PLATEAU、STAC、OGC等の構成済みProviderへ委譲され、それ以外は明示representationと
`DPF:downloadURLs` が揃う場合だけDirectへfallbackします。`time` は未対応diagnosticになり、
landing pageだけの結果は返しません。Directは明示形式を保持し、Nativeの形式は検索時点では不明です。
[DPFの詳細と制約](api/adapters/mlit-dpf.md)を参照してください。Directはfallback専用なので、
target ruleの委譲先には指定できません。

```python
from rhinestone.models import SearchQuery

results = app.search(SearchQuery(bbox=(139.5, 35.5, 140.0, 36.0), limit=10))
```

## ライセンス

CKAN系の検索（汎用CKAN、G空間情報センター、PLATEAU、search.ckan.jp）の`metadata.license`は、
Datasetの`license_title`を独自ライセンス名も含めてそのまま保持し、ない場合は`license_id`を使います。
`notspecified`や空文字からは何も推測せず`None`にします。ライセンス名で検索結果を除外しません。
`license_url`などの参照情報は`metadata.raw`で確認してください。`None`は利用条件がないことを
意味しないため、配布元を確認してください。

## Resourceを選んで開く

```python
resource = results[0]
print(resource.title)
print(resource.metadata)
print(resource.uri)
print(resource.reference)

data = app.open(resource, "rasterio", runtime=rasterio)
```

1つのResourceは1つの配信対象を表します。CredentialのsecretやRuntime実体は保持しません。

- `reference`: 取得先Provider ID、dataset ID、distribution/resource ID、非秘密のparameters
- `metadata` / `provenance`: 配信対象の情報と来歴
- `format` / `media_type`: 明示された配信形式。`formats`はその1形式の集合（不明なら空集合）
- `access_plan`: 配信の実行契約。検索時点で取得先への問い合わせが必要な場合は`None`
- `discovery`: 発見元のmetadata、provenance、raw metadataを分離した記録
- `discovered_by`: discoveryがある場合はそのProvider ID、それ以外はreferenceのProvider ID

横断CKAN検索では、`discovered_by="search-ckan-jp"`、`reference.provider_id="direct"`
のようになります。配信側のmetadata/provenanceと検索元の`discovery`は別々に保持します。

国交DPFのnative targetは、取得先ProviderのReferenceと`access_plan=None`を返します。
`app.open(resource, ...)`はReferenceから対象を取得して実行し、DPFのDiscoveryRecordを保持します。
取得先への明示的な問い合わせには`app.load(resource)`を使えます。
`app.search()`やトップレベルの`search()`が返すResourceには検索したアプリケーションの
コンテキストが付くため、`resource.open("rasterio", runtime=rasterio)`でも開けます。
AccessPlanが未確定なら、この呼び出しもReferenceから対象を読み込んで実行します。
元のResourceは不変であり、呼び出し後もその`access_plan`は書き換わりません。

一方、`Resource.from_dict()`で復元したResourceなど、コンテキストを持たないdetachedな値の
`resource.open()`は、AccessPlanの有無にかかわらず問い合わせずに失敗します。
`app.open(resource, ...)`へ渡すか、`app.bind(resource)`の戻り値で`open()`を使います。
未知形式の配信はURLから形式を推測せず、取得後もAccessPlanが生成できなければopenに失敗します。

## 結果の順序

Provider の検索は同期 API の内部で最大4件まで並行実行します。
検索全体は対象 Provider の処理完了を待って返ります。完了順にかかわらず、
結果、診断情報、`executions` は Catalog / configuration 順にまとめます。
各 Provider 内の結果順と診断順も維持します。

単一Providerでは、iterationと整数indexingはProviderが返した順序をそのまま使います。
複数Providerでは、`catalog`へ構成したProvider順にgroupを連結し、
各group内ではProviderが返した順序を保ちます。したがって`results[0]`は最初に構成した
Providerの先頭結果であり、Providerを横断した「最も関連度が高い結果」ではありません。

Rhinestoneは共通scoreやrerankerを持たないため、異なるProviderのrankingを比較しません。
Provider IDの辞書順もrankingには使われず、Provider IDをrenameしても構成位置が同じなら
iteration順は変わりません。Provider固有のrankingを扱う場合は、
`results.items()`、`results.keys()`、`results["provider-id"]`でgroupごとに参照してください。

## 検索条件

各Providerは対応する条件だけを受け取ります。例えば`text`に対応するCKANと`bbox`に対応するSTACを構成している場合、両方を指定しても検索全体は失敗しません。

STAC検索では、`data` roleのassetをそれぞれ別Resourceへ展開します。対象assetがないItemは`detail="missing_data_asset"`、ID・collection・properties・assets・配信metadataが不正なItemは`detail="invalid_item"`としてスキップします。CKANとG空間情報センターの検索では必須のresource IDが欠けたitemを、G空間情報センターではDataset IDが欠けたDatasetも、OGC Features検索ではID欠損や不正なpropertiesを持つFeatureを、他の正常な結果を失わせずにスキップします。CKANの空文字・型不正・資格情報埋め込みなど不正なResource URLは`detail="invalid_resource_url"`として項目単位で隔離し、同じDatasetの正常なResourceへ保持されるraw metadataでは拒否URLを`[redacted]`へ置換します。`SearchResults.diagnostics`の`reason="item_skipped"`、`resource_identifier`、`detail`から対象Itemと理由を確認できます。識別子自体が欠けている場合、`resource_identifier`は`None`になり、`detail`が安定した理由コードを示します。

`providers`を指定しない検索では、`text`、`area`、`bbox`のいずれかを適用できないProviderは
検索しません。例えば`text`を受け取らないSTACは本文指定の検索から、`bbox`を受け取らない
CKANやsearch.ckan.jpはbbox指定の検索から外れます。診断は`reason="unsupported"`、
`detail="not_searched"`です。条件が無視されると承知のうえで候補が必要な場合は、
`providers`にそのProviderを指定します。この場合は対応する条件だけを渡し、
`detail`のない`unsupported`診断を残します。`time`の未対応だけでは除外しません。
`area`をbboxや本文へ投影できるProviderは、適用できたものとして扱います。

適用されなかった条件は`results.diagnostics`で確認できます。

```python
for diagnostic in results.diagnostics:
    print(
        diagnostic.source_id,
        diagnostic.reason,
        diagnostic.skipped_conditions,
        diagnostic.missing_conditions,
    )
```

### 0件や件数不足の理由

0件は配布が存在しないことを意味しません。次の`reason`で理由を区別します。

| `reason` / `detail` | 起きたこと | 次にできること |
|---|---|---|
| `empty_response` | Providerは正常に応答し、該当するDatasetが0件だった | 検索語や地域を変える。別のProviderを使う |
| `format_excluded` / `format_mismatch` | `excluded_count`件の配布が指定と異なる形式を宣言していた | `format`を広げるか省略する |
| `format_excluded` / `unverified_format` | `excluded_count`件の配布は形式が未確認（形式の宣言なし、`zip`、`url`） | `format`を省略し、`resource.formats`と配布元を確認する |
| `unsupported` / `missing_required` | 条件がProviderへ適用されなかった | `skipped_conditions` / `missing_conditions`を確認する |
| `format_fallback` / `csv` | `FormatPreset.PYOGRIO`の検索が全提供元で0件だったため、そのProviderはCSVを返した | `resource.format`を確認する。CSVに位置があるとは限らず、地図にするには座標列を指定する |
| `partial_search` | 取得範囲の一部しか確認していない | `limit`を指定するか、`detail`に応じて条件を変える |
| `provider_failure` | Providerの取得・解釈に失敗した | 時間をおいて再試行するか、Credentialを確認する |

`excluded_count`は実際に確認した範囲の件数です。`limit`に達した後や未取得pageの配布は
含みません。未確認の配布は結果に混ぜません。`empty_response`は組み込みの汎用CKAN、
PLATEAU、G空間情報センター、search.ckan.jpが返します。`partial_search` /
`first_page_only`は同じProviderが`limit=None`で後続pageを残した場合に返します。
MLIT DPFのように検索前に形式で対象を絞るProviderは、除外件数を返しません。
理由のdiagnosticがない0件は、上記のいずれにも分類できない場合です。

指定条件とProviderの対応が一つもないProviderは、空の検索を実行せずスキップします。Providerに必須条件がある場合、その条件が指定されていないProviderも検索せずスキップします。`diagnostic.reason`は通常`unsupported`または`missing_required`で、後者では`missing_conditions`に不足条件が入ります。地名を解決できなかった場合は`area_resolution_failed`です。

Providerの通信・metadata取得・response解釈に失敗した場合は、失敗したProviderだけを隔離し、他のProviderの検索結果を返します。この場合は`reason="provider_failure"`となり、`failure_type`に`metadata`または`response`が入ります。検索に必要なCredentialが未登録の場合も同様に隔離し、`failure_type="credential"`を返します。これにより、APIキーを設定していない組み込みProviderがあっても、他のProviderの横断検索は継続します。Provider障害の診断には例外メッセージやtracebackを含めません。全Providerがこの種の障害になった場合も、空の`SearchResults`と診断を返します。一方、検索クエリの検証失敗、Credential factoryの故障、予期しないプログラムエラーはProvider障害として握りつぶしません。

## 実行時間と対応表

`results.executions` は実行した Provider ごとの `source_id`、`elapsed_ms`、`result_count` を
構成順で返します。計測値は Adapter 呼び出し時間であり、provider 間の relevance ranking には
使用しません。fixture / fake transport による性能回帰テストや、アプリケーション側の計測に
利用できます。

各 Adapter の条件、絞り込み段階、ページング、既知の境界は
[検索能力の対照表](search-capabilities.md)を参照してください。
