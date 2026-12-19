# PyogrioAdapter（pyogrio実行アダプター）

`PyogrioAdapter` は選択済み vector AccessPlan を利用者提供の pyogrio runtime で読み込みます。

[Runtime Adapter 一覧](../runtime-adapters.md) · 選択名: `pyogrio` · priority: `10`

Rhinestone の representation registry で `vector` と明示された Shapefile、GeoJSON、
GeoPackage、FlatGeobuf、GML、KML、CityGML に対応します。runtime は
`read_dataframe(uri, **options)` を提供する必要があります。`AccessPlan.options` の `layer` と `encoding` を
キーワード引数として渡します。`layer` は空白だけではない文字列で指定します。
未指定の場合は pyogrio の既定動作に従い、存在しないレイヤー名を指定すると
`ResourceAccessError` になります。`kind="file"`かつ`options["archive"]="zip"`の
AccessPlanはGDAL VSI URIに変換するため、
ZIP Shapefile も通常どおり `resource.open("pyogrio", runtime=pyogrio)` で読み込めます。remote ZIP は
`/vsizip//vsicurl/` を使用し、明示された `entry_point` があればその member を指定します。

対応判定は `AccessPlan.format` とrepresentation registryに基づきます。URL suffix や
archive の内容は調べず、entry point も推測しません。選択できても、利用者の pyogrio/GDAL 環境に対応 read driver が
ない場合や、geometry / field type を読めない場合は、`open()` が `ResourceAccessError` を
送出します。
