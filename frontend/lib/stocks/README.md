# 登録フォームから在庫登録APIへのデータ変換

在庫登録画面（`/items/new`）は、この共通変換で検証・変換した結果を既存の `stockApi.createStock` に渡します。期限切れの場合は、同じペイロードを確認ダイアログの承認後に送ります。変換モジュールは通信を持ちません。

## 入出力

`toStockCreateRequest(values, reviewFields)` は、#46の登録フォーム形式を受け取ります。#65の画面値を使う場合は `toStockCreateRequestFromForm(values, reviewFields)` を呼びます。`month_only` に応じて `expires_month` または `expires_on` だけを選び、精度を `month` / `day` にして既存変換関数へ渡します。月末計算・入力検証・API JSON生成は#46側だけで行います。`content_amount`・`content_unit` は任意項目です。

- 成功：`{ ok: true, payload }`。`payload` は `POST /v1/stocks` の登録リクエストです。
- 失敗：`{ ok: false, errors }`。`errors` はフォームの項目名と表示用メッセージです。失敗時は部分的なpayloadを返しません。
- 写真候補の場合は、呼び出し側が未確認の `review_fields` を第2引数に渡してください。未確認の項目が残っている間は失敗します。AIが返した候補そのものではなく、利用者が確認・修正したフォーム値を渡します。

```ts
import { toStockCreateRequest } from "./to-stock-create-request";

// values: フォームの値、review: 利用者がまだ確認していない項目名
const result = toStockCreateRequest(values, review);
if (!result.ok) {
  // result.errors を各入力欄に表示する。
} else {
  const payload = result.payload;
  // 利用側がペイロードを送信する。
}
```

#65のフォーム値を渡し、エラーを画面項目名へ変換する例：

```ts
import { mapStockFormErrors, toStockCreateRequestFromForm } from "./stock-form-payload";

const result = toStockCreateRequestFromForm(values, reviewFields);
if (!result.ok) {
  // expires_on / expiry_precision は expiry、content_unit は content_amount に対応する。
  setErrors(mapStockFormErrors(result.errors));
}
```

## 変換・検証すること

| 入力                                   | APIへ渡す値                                                             |
| -------------------------------------- | ----------------------------------------------------------------------- |
| `2027-02`・精度month                   | `2027-02-28`・精度month。うるう年は月末を計算                           |
| 正しい年月日・精度day                  | その日付を維持。過去の日付も一律拒否しない                              |
| 個数が文字列の`0`                      | 数値の0。空欄や空白は0へ補完せず入力エラー                              |
| 個数管理                               | quantity・unit_codeを指定し、remaining_levelは省略                      |
| 大袋                                   | full/half/lowを指定し、quantity・unit_codeは省略。新規登録のemptyは拒否 |
| 任意の小分類・保管場所・期限種類の空欄 | null                                                                    |
| 期限種類 `estimated`                   | 入力された期限と精度を保持し、期限の種類を `estimated` として送る       |
| 通常の大分類                           | category_major_customをnullにする                                       |
| 大分類other                            | 1〜20文字の空白だけでない補足を要求                                     |
| 内容量の未入力                         | content_amount・content_unitを両方nullにする                            |
| 内容量の入力あり                       | 0より大きく999999.99以下、小数2桁まで、単位g/mlとセット。丸めない       |

画面用の `toStockCreateRequestFromForm` は、商品名と自由入力分類名を `trim()` してから共通変換に渡します。単体の `toStockCreateRequest` は受け取った文字列を保持します。商品名は50文字、自由入力分類名は20文字を上限とし、APIと同じくUnicodeコードポイントで数えます。分類・単位等のコードの存在や親子関係は、保存API側で正式なDBマスターに照合します。このモジュールに固定マスター一覧は持ちません。

送信項目を明示的に組み立てるため、家庭ID、画像、review_fields等のメタデータは入りません。`input_method`・`template_id` はmainの登録スキーマに未定義のため、ここで独自に追加していません。精米年月日を期限へ読み替える等、未合意の期限ルールも追加していません。

## テスト

Node.js 22と既存のnpm依存関係を使い、`frontend/` で実行します。新しいテストフレームワークは追加していません。

```sh
npm ci
npm run test:stock-form-payload
npx tsc --noEmit
```

テスト実行時だけ既存のTypeScriptコンパイラで一時ディレクトリへ出力し、Node標準のテストランナーで実行して、一時ファイルを削除します。日付の切り替え、入力境界、未確認項目の拒否、`estimated`、画面の送信停止、期限切れ確認後に同じペイロードを送ることを検証します。

ホストのNodeを使わない場合、リポジトリルートで実行します。

```sh
docker build -t stock-form-payload-check frontend
docker run --rm stock-form-payload-check npm run test:stock-form-payload
docker run --rm stock-form-payload-check npx tsc --noEmit
```

## API契約

`backend/schemas/stock.py` と `docs/API設計.md` §3を基準にしています。`estimated` の期限は利用者が入力します。写真候補をフォームにつなぐ際は、呼び出し側から未確認項目を渡します。
