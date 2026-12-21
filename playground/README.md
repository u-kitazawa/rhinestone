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

公開環境で検索結果の任意URIをサーバーから取得することは避けます。
プレビューは既存Showcaseの那須塩原市の公園GeoJSON（最大100地点）と
国土地理院標準地図の固定位置PNGタイルのみ、1MiBの取得上限・リダイレクト禁止で
明示操作時に取得します。検索結果のURIと形式を検証してから取得します。
GeoTIFF、ZIP/Shapefile等の汎用プレビューは未対応です。
プレビュー描画は利用側の処理であり、Coreは変更していません。
その他のデータはPlanを取得して手元のRuntimeで開けます。
出典と条件は[Showcase](../showcase/README.md)と
[国土地理院のタイル利用条件](https://maps.gsi.go.jp/development/ichiran.html#std)を参照。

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
CIでは外部Providerに接続せず検索をfixtureで検証する。
