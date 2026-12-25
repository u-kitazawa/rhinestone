# GeospatialJpAdapter（G空間情報センター）

[Provider Adapter 一覧](../provider-adapters.md) · adapter type: `geospatial-jp`

組み込みProvider `geospatial-jp` は専用Adapterを使用します。
CKANの `resource_show` / `package_show` による解決処理を共有し、検索戦略だけを独立させています。
具象 `CkanAdapter` の継承ではなく、共通のCKAN clientを構成して利用します。
他のCKAN ProviderとPLATEAU専用Providerの検索挙動は変更しません。

## 設定と入出力

Providerの `endpoint` はCatalogから渡されます。`credential`、`credential_header`、
`credential_scheme` も設定できます。公開検索のためのAPIトークンは通常不要です。
`Reference.parameters` は `resource_id` が必須で、任意の `endpoint` はProvider設定と一致する必要があります。
`spatial_search` はこのProviderの構成項目ではありません。

検索条件は `text`、`area`、`format`、`limit` です。bboxとtimeは未対応diagnosticになります。
共通処理は `area` をKnowledge Adapterで検証・正規化し、正式区域名として専用Adapterへ渡します。
本文への連結やbboxへの変換は行いません。

検索は配信単位の `Resource` を返します。`reference` は同じProviderの `resource_id` を持つ `Reference` です。
packageとresourceのmetadataは `metadata.raw`、実際の検索APIパラメータは
`provenance.query_parameters` に保持します。解決後の形式とURLはCKANの宣言を使います。

## 検索戦略

`text` は空白（全角空白を含む）で分割し、各語をタイトル全体の検索項目
`title_string` と `tags` で部分一致検索します。各語内はOR、語と語は明示的ANDです。
例えば `川 洪水` は次の条件になります。

```text
(title_string:*川* OR tags:*川*) AND (title_string:*洪水* OR tags:*洪水*)
```

`川` は `河川` のほか `神奈川県` にも文字どおり一致します。各語が別々の項目
（タイトルとタグ等）に一致しても取得します。

通常検索で形式照合後の件数が `limit` に届かない場合は、各語の対象にDataset説明 `notes` と
配布説明 `res_description` を加えた補完検索を行います。全語が通常のタイトル・タグだけで
一致するDatasetは補完検索から除外します。`limit=None` の場合は通常・補完とも各検索段階の
先頭pageを取得します。例えば `小学校` の補完条件は次のとおりです。

```text
(title_string:*小学校* OR tags:*小学校* OR notes:*小学校* OR res_description:*小学校*) AND NOT ((title_string:*小学校* OR tags:*小学校*))
```

通常結果を先に返し、補完結果を後ろに追加します。どちらの経路かは既存の
`provenance.query_parameters["q"]` に保持された実際の条件（補完条件は `notes`・`res_description` と
通常条件の除外を含む）で区別できます。これはDataset上の検索経路であり、個々のResourceの
説明文一致や内容適合を保証しません。検索時に配布ファイルを取得しません。
Solrの特殊記号をエスケープし、利用者の `OR`、ワイルドカード、field指定を検索演算子として
解釈しません。前後のワイルドカードと検索演算子はAdapterが生成します。
本文未指定（`text=None`）は `q=*:*` です。明示的な空文字・空白だけの本文は、
共通の入力検証で通信前に `ConfigValidationError` になります。
大文字・小文字等の照合はProviderの索引に従い、全Datasetでの一致を保証するものではありません。

`area` がある場合は、通常・補完のそれぞれで次の段階を順に検索します。各段階で、本文条件にAPI側の
`area`・`tags` のOR条件を `fq` として加える経路と、本文にその段階の地域名をANDで
加える経路を併用します。地域指定があるときに地域無指定の通常検索を混ぜません。

1. 指定した地域。都道府県指定では、`都道府県_市区町村` のprefix条件も含めます。
2. 市区町村指定の場合、その市区町村を含む都道府県。隣接・同県の別市区町村をprefixで追加しません。
3. 対象都道府県を含む地方（例: 島根県なら `中国` / `中国地方`）。
4. `全国` / `日本全国`。

例えば、島根県の最初の条件は次のとおりです。

```text
q=(title_string:*河川* OR tags:*河川*)
fq=(area:"島根県" OR tags:"島根県" OR area:島根県_* OR tags:島根県_*)
```

補完経路は `q=(title_string:*河川* OR tags:*河川*) AND "島根県"` です。応答にareaがあってもarea検索に一致せず、
地域タグもないDatasetを地域名付き本文検索で拾います。API側で候補を絞ったうえで、
両経路の応答の `area`・タグがその検索段階の地域関係に一致することを照合します。
説明文に地域名が出るだけの候補や、地域情報不足で一致を確認できない候補は追加しません。
地域名が全文検索に一致せず、areaも検索索引に反映されず、地域タグもないDatasetは取得できません。

検索の演算子とprefixはAdapterが組み立てます。利用者の本文はリテラルのままです。
市区町村はProviderの `都道府県_市区町村` 表記と区切りなし表記を検索します。
郡名付きの区域名は、組み込み行政区域snapshotの都道府県付き別名を使います。
例えば `北海道虻田郡ニセコ町` は `北海道_ニセコ町` / `北海道ニセコ町` を検索します。
`郡山市`のような市名から文字を削除したり、都道府県のない別名で他県を一致させたりはしません。

APIから取得したpage内では、packageの `area` と `tags[].name` による地域一致、
本文語と完全一致するタグ数、Providerの応答順で安定して並べます。
`area` にカンマ区切りの複数地域がある場合は、分割して比較します。raw metadataは変更しません。
指定地域、含有都道府県、地方、全国の順は通常・補完それぞれの検索段階の順で保証します。
通常検索の広域候補も補完検索の指定地域候補より先になります。
地域に該当するAPI候補がなければ0件となり、他県の通常検索で件数を埋めません。
地域指定がない場合も、通常・補完の順で本文条件だけを検索します。

これはDataset metadata上の地域関係であり、各Resourceの地理的範囲の保証ではありません。
複数地域のDatasetから得た個々のResourceが指定地域向けとは断定しません。
Resourceの名前から地域を推測せず、ファイルの内容による空間的な切り出しも行いません。
Provider横断の順位付けは行いません。

## Resource展開とページング

各検索段階で両経路から100 Datasetずつ取得します。取得範囲は最大200 Datasetです。
地域照合と重複排除の後、各Datasetの最初のResource、
各Datasetの次のResource、と巡回して展開します。形式を照合してから巡回するため、
不一致Resourceで上位が埋まりません。Resource IDも検索全体で重複を除きます。

`limit` は形式照合後のResource数です。不足する場合は同じ検索段階の次pageを `start` で取得します。
その段階の両経路が終了しても不足するときだけ、次の広域段階へ進みます。
通常検索の全段階を終えても不足するときだけ、補完検索へ進みます。
地域指定・単一語・有限の `limit` では、まず補完検索の地域条件を一つの検索式にまとめます。
応答件数が先頭pageの全件と一致し、すべてのDatasetがオブジェクトの場合、
取得済みの応答を従来の地域段階に分けて処理します。この場合、補完経路のProvider応答順は
統合した検索式の応答順です。統合問い合わせが失敗した場合や全件を取得できない場合は従来の段階別検索へ戻り、
その検索の失敗は通常どおり通知します。
Dataset IDとResource IDの重複排除は通常・補完の全経路で共有します。
巡回展開はpageごとで、全Datasetの事前取得や全件の一括ランキングは行いません。
`limit=None` は通常・補完それぞれの各段階・各経路の最初のpageだけ、`limit=0` は通信なしです。
本文未指定の場合は補完検索がなく、本文を指定した場合は通常検索で不足すると追加通信が発生します。
Providerが1pageで返す件数が100より少なくても、`count` に従って次pageへ進みます。
`count` 不正や宣言件数より前の空pageは応答エラーとして診断されます。

`format` はResourceの宣言済みformatか対応media typeで照合し、URL拡張子から推測しません。
通常のCKANと同じcanonical形式とUNKNOWNの扱いを使います。

## 例

```python
from rhinestone import Reference, Format, ProviderId, configure
from rhinestone.catalogs import BUILTIN

app = configure(catalog=BUILTIN)
results = app.search(
    text="河川",
    area="神奈川県",
    format=(Format.GEOJSON,),
    limit=5,
    providers=[ProviderId.GEOSPATIAL_JP],
)
for result in results[ProviderId.GEOSPATIAL_JP]:
    print(result.title, result.provenance.query_parameters)

# resource_idは公式APIで取得した実際のIDに置き換える。
resource = app.load(
    Reference(ProviderId.GEOSPATIAL_JP, parameters={"resource_id": "resource-uuid"})
)
```

## 検証範囲

[公式API資料](https://front.geospatial.jp/how_to_use/manual8/)に掲載されたAction APIを使用します。
2026-10-06にユーザーの環境で `q="河川"&fq=tags:"島根県"` の成功と、
`q="河川"&fq=area:"島根県"` の `success=true, count=5` を確認しました。
実Datasetにカンマ区切りの複数地域が格納されることも確認済みです。
同日ユーザー環境で、三重県の国土数値情報（ダム）は
`q="国土数値" AND "ダム"&fq=area:"三重県"` が0件、
`q="国土数値" AND "ダム" AND "三重県"` は `success=true, count=1` でした。
返されたDatasetに `area="三重県"` があり、タグは `国交DPF` のみ、ResourceはGeoJSONです。
この観測応答の必要項目をfixtureに保存して索引不一致の回帰を検証しています。

OR式と市区町村prefix検索は[CKAN Action APIのSolr契約](https://docs.ckan.org/en/2.11/api/#ckan.logic.action.get.package_search)
に従いますが、G空間の現索引に対する組合せ・prefixの実API検証は未完了です。
この実装環境からの通信はHTTP 403で、修正後の検索品質をライブ比較できていません。
合成fixtureとユーザー提供の観測応答の抜粋を区別し、通常CIは外部APIに依存しません。

2026-10-06にユーザー環境で、島根県河川DEMのDataset IDを `fq` に指定し、
`q=*:*`、`title:*川*`、`title_string:*川*`、`tags:*川*` がいずれも
`success=true, count=1` と確認されました。`name:shimane*` は0件のため名前検索は採用しません。
package_showの観測metadataの抜粋をfixture化し、公開APIからの部分一致条件生成とmetadata保持を
回帰検証しています。OR・ANDの組合せと記号エスケープのライブ検証は未完了です。

2026-12-23に北海道の学校配布について、タイトル・タグ検索「小学校」は0件、
説明文を加えて通常一致を除外した補完条件は1件を返すことを公開 `package_search` で確認しました。
「学校」の通常検索に同Datasetが現れ、補完検索には現れないことも確認しています。
全シナリオの内容適合率・通信量・所要時間への影響は [#307](https://github.com/u-kitazawa/rhinestone/issues/307) で継続確認します。
