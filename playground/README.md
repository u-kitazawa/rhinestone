# Rhinestone Playground

Colabなしで組み込みProviderの実際の検索、Resource詳細、検索診断、
対応するPythonコード、AccessPlan JSONを確認できるStreamlitアプリです。
Coreと分離した利用例で、APIキーや任意Python実行は提供しません。

## ローカル起動

リポジトリルートでPython 3.12の専用仮想環境を用意してください。

```sh
python -m venv ../rhinestone-playground-venv
source ../rhinestone-playground-venv/bin/activate
pip install -r playground/requirements.txt
streamlit run playground/app.py
```

検索は明示的な検索ボタンでのみ実行し、結果はセッション内に保持します。
件数はProviderごとのResource上限であり、通信量・HTTP回数の上限ではありません。
空の全件検索は避け、APIキー不要のProviderだけを選択できます。
検索条件を適用できないProviderや部分失敗は診断に表示されます。

## 対応プレビュー

Resourceを明示選択して「実データをプレビュー」を押すと、配布形式に応じて
下流の既存ライブラリで開きます。固定データや提供元のホワイトリストはありません。
CoreのAccessPlan・明示された形式を尊重し、Planのない配布物は利用者が形式を
明示指定した場合だけ下流プレビューを試せます（CoreのPlanは生成しません）。

| 種類 | 対応形式・処理 |
| --- | --- |
| ベクター | GeoJSON、Shapefile、GeoPackage、KML、GML/CityGML、FlatGeobuf、GPX（Fiona/GDAL） |
| ラスター | GeoTIFF、COG、NetCDF、JPEG2000、PNG、JPEG（Rasterio/GDALの対応ドライバー） |
| 表 | CSV、TSV、JSON、Excel（xlsx/xls）、先頭の行・列 |
| アーカイブ | ZIP内の対応ファイル・Shapefile関連ファイルを保持して展開し、明示entry_pointまたは先頭3ファイルを表示 |
| タイル | XYZ画像、MVT/PBF（座標・ズーム指定） |
| WMS | GetCapabilitiesのレイヤー名表示、指定レイヤーのGetMap（日本周辺、EPSG:4326） |

実データの構成・提供元・インストールされたGDALドライバーによって読み込めない場合があります。
CityGMLの3D描画、NetCDFの複数サブデータセット選択、複数ZIPの再帰展開、
単独Shapefileの関連ファイル推測、認証付きサービス、WFS/OGC API Featuresの汎用クエリは提供しません。
対応不可・処理上限の場合にも検索結果とPlanを維持します。

### 公開環境の制限

- HTTP/HTTPSの標準ポートのみ。DNSの全解決結果が公開IPであることを確認し、
  検証済み数値IPへ接続、HTTPS証明書を検証します。リダイレクトも同様に検査します。
  任意URLの直接入力・資格情報の入力はできません。
- 1回の取得32MiB（全Rangeの合算）、128リクエスト、最大35秒の通信予算。
  GeoTIFF/COGはRange対応時に必要なブロックを読み取り、全量取得しません。
- ZIPは最大64MiB・256項目、親ディレクトリ参照・特殊ファイル・暗号化を拒否。
  対応形式と必要な関連ファイルだけを一時ディレクトリへ展開する。
- ベクター最大500地物・5レイヤー/ファイル、座標をEPSG:4326へ変換し簡略化。
  ラスターはバンド1を256×256に縮小。表は100行・30列。
  ZIPは最大3ファイルのプレビュー。出力4MiB。
- プレビューは別プロセスで処理し、Linuxでは1.5GiBアドレス空間・CPU30秒、
  全OSで40秒のタイムアウト、1プロセスずつ実行。Linuxのローカルファイル解析では
  libseccomp2で外部ソケット接続・追加プログラム起動を禁止。
  TIFFのRange取得も専用の通信子プロセスへ分離し、ネイティブ解析側のネットワークを禁止。
  通信プロセスは選択URIのバイト範囲のみを受け取り、取得予算を共有する。
  外部overview参照は拒否し、GDALに遠隔URLを渡さない。
  これはデモ用の制限であり、完全なマルチテナント解析サンドボックスではない。
- Linuxではlibseccomp2が必要。Community Cloudではルートのpackages.txtから導入。
  他OSでのローカル試用にはLinux固有の制限がないため、公開運用はLinuxを推奨する。

プレビュー描画・取得容量制限は下流利用例の処理であり、Coreは変更していません。
出典・ライセンスは選択したResourceの詳細と配布元の条件を参照してください。
[Showcase](../showcase/README.md)のデータも検索結果から選べます。

## Streamlit Community Cloud

[Community Cloud](https://share.streamlit.io/)でGitHubアカウントを連携し、
Create appからリポジトリを選択する（管理者権限が必要）。

| 設定 | 検証用 | 公開用 |
| --- | --- | --- |
| Repository | u-kitazawa/rhinestone | u-kitazawa/rhinestone |
| Branch | develop | main |
| Main file path | playground/app.py | playground/app.py |
| Python | 3.12 | 3.12 |

利用可能なサブドメインをそれぞれ選ぶ。初回デプロイ後、対象ブランチへの
マージが自動反映される。依存変更は再インストールされる。
CI成功をブランチ保護のマージ条件にすることでCI後に反映する。
PR単位の自動プレビューは含まない。初回のアカウント連携・公開URL発行は手動。
12時間無通信の場合は休止する。公開URLは実際に確認してからREADMEに記載する。

## テスト

専用仮想環境で `pip install pytest` 後、
`pytest playground/tests -o addopts=""` を実行する。
CIでは外部Providerに接続せず、実際のGISファイルfixture、通信制限、画面操作を検証する。
