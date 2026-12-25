# 国土数値情報

`ksj` は国土交通省の「国土数値情報ダウンロードサイト」の配布ZIPを、データ種別・地域・年度から
探すAdapterです。組み込みの`ProviderId.KSJ`を使います。

[Provider Adapter 一覧](../provider-adapters.md) · adapter type: `ksj`

```python
import pyogrio
import rhinestone as rs

results = rs.search(
    text="行政区域",
    area="大阪府枚方市",
    providers=[rs.ProviderId.KSJ],
    format=(rs.FormatPreset.PYOGRIO,),
    limit=3,
)
for resource in results:
    print(resource.title, resource.uri, resource.metadata.license)

frame = results[0].open("pyogrio", runtime=pyogrio)
```

## 検索

- `text`: 空白区切りの全語を、データ名・データコード・地域・年度・ファイル名・レイヤー名に部分一致させます。
  データ名にない次の語も一致します: 「学区」「通学区域」（小学校区・中学校区）、「鉄道駅」
  （鉄道の駅レイヤー、駅別乗降客数）、「保育所」（福祉施設）、「避難所」（避難施設）。
  一致した配布には他の施設種別も含まれるため、開いた後に属性で絞り込んでください。
- `area`: 都道府県の配布を全国版より先に返します。市区町村を指定しても配布単位は都道府県です。
  用途地域だけは市区町村ごとのレイヤーがあり、指定した市区町村のものだけを返します。
  地方・地方整備局・メッシュ単位の配布は`area`指定では返らないため、`text`で指定します。
- `format`: 下記の形式が確定した配布だけが一致します。それ以外は`zip`で、除外件数は
  `format_excluded` / `unverified_format`の診断になります。
- `limit`: 未指定は50件で打ち切り、`partial_search`診断を返します。
- 結果は地域、データ名、年度の新しい順です。

## 配布一覧

公式の一覧APIがないため、公式ページから生成した一覧
（`catalogs/ksj_index.json.gz`、生成日は`metadata.raw["index_generated"]`）を同梱します。
検索は通信せず、`open()`で選んだZIPだけを取得します。生成後に公開された配布は含みません。

保守者は`python scripts/generate_ksj_index.py --cache <dir>`で更新し、差分を確認してcommitします。
HTMLの解析はこのスクリプトに限る例外で、実行時には行いません。

## 形式

形式は、公式ページの形式欄、またはZIPの目次の確認で確定します。目次を確認するのは、
データ種別と地域の組ごとの最新年度だけです。ShapefileとUTF-8版を優先し、ZIP内の
レイヤーは別々のResourceにします。10ファイルを超えるZIPと過去年度の多くは`zip`のままです。
開くには配布内容を確認して[形式を指定](../../resolve-and-open.md#zipと明示形式)してください。

## 利用条件

データごとに利用条件が異なり、**非商用**のデータがあります。`metadata.license`は条件欄の
最初の区分だけです。利用前に`metadata.raw["terms"]`と`metadata.raw["dataset_page"]`、
[国土数値情報の利用規約](https://nlftp.mlit.go.jp/ksj/other/agreement.html)を確認し、出典を記載してください。
