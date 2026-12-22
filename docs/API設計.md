# API設計

> バージョン：v0.3.13
>
> 更新日：2026-12-19
>
> 作成担当：ゆり

## 概要

本書は、ローリングストックアプリのAPI仕様を定義する。公開APIのエンドポイント、認証、リクエスト・レスポンス、エラー、期待動作を記載する。DBの物理設計や環境構築の詳細は、それぞれの設計書を参照する。

掲載するJSONは**構造と値の意味を説明する例**であり、実データではない。例中の在庫・家庭・家族・提案・レシピなどのIDは、DBの `bigint` に対応する**数字の文字列**（例：`"101"`）で統一する。

### API共通仕様・記載規則

- **API仕様の適用範囲**：エンドポイント、HTTPメソッド、認証、リクエスト・レスポンス、入力制約、エラー応答を定義する。確定した仕様をフロントエンド・バックエンド間の実装基準とする。
- **サンプルデータ**：JSON例の値は説明用であり、実データではない。抜粋例は完全なレスポンス仕様ではない。完全な入出力定義がないエンドポイントは、実装・接続前にスキーマを定義する。
- **未確定仕様・既知の制約**：本文に「未定」と記載された項目および§11で未確定とした判断は仕様確定前である。関連設計との整合確認後、本書に正式な仕様を反映する。「既知の制約・対応見送り」は現行動作に制約を残す方針であり、未確定の判断や不具合解消とは区別する。
- **関連設計との境界**：業務ルールは要件定義、画面の操作・表示は画面設計、永続化方式はDB設計、実行環境と内部通信は技術選定を参照する。公開APIの仕様に影響する決定は本書へ反映する。
- **データ型・省略規則**：`string` / `integer` / `number` / `boolean` / `null` はJSON型。特記がなければレスポンスのキーは省略せず、該当値なしは許可された項目のみ `null` を使う。リクエストの省略・nullはAPIごとの条件に従う。

### 本書の範囲と仕様の区分

本文をAPIの実装・接続基準とし、未確定の判断と既知の制約に関する確認事項を§11に集約する。業務要件・画面操作・永続化方式の詳細は§12の関連設計書を参照する。

### 標準的なAPI利用フロー

```text
Firebaseログイン
  → POST /v1/me/bootstrap（初回だけ作成、再送しても重複なし）
  → GET /v1/me（初期設定状態）
  → PUT /v1/family（家族条件を保存）
  → GET /v1/stock-options・GET /v1/stock-templates（登録フォームの選択肢）
  → POST /v1/stocks（在庫登録）
  → GET /v1/meal-suggestions または GET /v1/meal-plans?mode=normal（保存済みを照会する場合）
  → POST /v1/meal-suggestions または POST /v1/meal-plans（明示的に新しい提案を生成する場合）
  → GET /v1/recipes/{id}?suggestion_id=...（選択した1食の詳細）
  → POST /v1/recipes/{id}/complete（その1食だけ確定・在庫更新）
```

各APIの実行要否は利用者の操作・初期設定状態により異なる。通常ログイン後の遷移先は`/items`であり、初回設定の分岐は画面側で管理する。保存済み取得APIの存在を、画面復帰時の接続・遷移がすべて決定済みであることと混同しない（§11）。

備蓄の買い物リストは、在庫一覧・3日分画面のどちらからでも `GET /v1/shopping-lists?days=3` で保存済みを表示し、利用者の明示操作でのみ `POST /v1/shopping-lists` を呼ぶ（§7-9）。閲覧でAI・再計算・提案回数の消費を行わない。保存済みの食事提案は専用GETで取得し、生成POSTを暗黙に再実行しない。取得JSONと未作成・失効時の契約は§7-4、画面で追加情報を必要とする範囲の判断は§11を参照する。

## 1. システム構成・共通仕様

### 1-1. API構成・認証認可

- 公開APIは `/v1` プレフィックスのREST形式。Next.js画面から呼び出す窓口を定義し、**バックエンドはFastAPI**、DBはPostgreSQLを採用する。実装時はOpenAPIと整合させる。
- 認証はFirebase Authentication（メール＋パスワード／Google）。ログイン・パスワード再設定はFirebase SDK側。FastAPI側の独自ログインAPIは設けない。
- **利用者向け公開API**は `Authorization: Bearer <Firebase ID token>` を受信し、検証済みの `uid` を取得する。実FirebaseのIDトークンはGoogleの公開鍵（証明書）を用いて署名・有効期限（`exp`）・対象プロジェクト（`aud`）・発行元（`iss`）を検証し、空でない128文字以内の文字列である`sub`をUIDとして使用する。この検証にサービスアカウントの秘密鍵は不要。`FIREBASE_AUTH_EMULATOR_HOST`が設定されたAuth Emulator環境では、従来どおりFirebase Admin SDKで検証する。**Stripe Webhookは例外**であり、Firebase認証ではなくStripe署名検証を必須とする（§8）。
- トークンなし・不正・期限切れは **401 `UNAUTHORIZED`**、Firebaseの証明書取得失敗・サービス利用不可は **503 `AUTH_SERVICE_UNAVAILABLE`** と区別する。503では「ログインの確認ができません。少し待ってからもう一度お試しください」と案内し、再ログインを求める401と混同しない。
- 家庭に属するデータを扱うAPIでは、`uid` → アプリユーザー → 家庭ID（`household_id`）を**サーバー側**で取得する。クライアントから渡された家庭IDや所有者IDで権限を決めない。共有マスターの`GET /v1/stock-options`・`GET /v1/stock-templates`・`GET /v1/food-tags`とレシピマスター単体取得は、**Firebase認証必須・家庭初期化不要**（§4-1・4-2・5-2・7-5）。用途タグは家庭固有のため、候補GETも家庭初期化が必要（§3-6）。在庫CRUDの家庭初期化必須・家庭間分離は変更しない。
- リクエスト本文・URLに含まれる在庫ID、家族メンバーID、提案ID、調理確定IDも、**必ず認証された家庭との関連を照合する**。キャッシュする場合は家庭単位のキー／認可を保証する。
- 認証トークンは公開APIで検証する。ブラウザからFastAPIへ直接接続し、CORSでは許可した画面のオリジンのみを受け付ける。

通常のJSONリクエスト例：

```http
Authorization: Bearer <Firebase ID token>
Content-Type: application/json
```

### 1-2. アカウント初期化

Firebase登録だけではアプリDBの家庭レコードは作られないため、初期化の窓口を設ける。

**`POST /v1/me/bootstrap`**：認証済み `uid` にアプリユーザー・家庭がなければ作成し、あれば既存の情報を返す。**同一uidからの再送で家庭を増やさない（冪等）**。ユーザーと家庭の作成は1トランザクションで行い、`firebase_uid` に一意制約を設ける。

**レスポンス例**：初回作成時は **201 Created**、同じ `uid` で再実行して既存ユーザー・家庭を返す場合は **200 OK**。レスポンスの構造は両者で共通とする。

```json
{
  "user_id": "201",
  "household_id": "301",
  "family_setup_complete": false
}
```

**`GET /v1/me`**：既存ユーザー・家庭と `family_setup_complete` を **200 OK** で返す。新規作成は行わない。Firebase認証済みでもアプリ側の初期化前であれば **404 `ACCOUNT_NOT_INITIALIZED`** を返し、フロントは `POST /v1/me/bootstrap` を実行する。`family_setup_complete: false` は初期化済み・家族設定未完了を表すため、404とは区別する。

MVPは**1家庭1アカウント**とし、複数アカウントによる家庭共有・招待はMVPに含めない。`firebase_uid` と家庭レコードを紐づけ、家庭初期化は重複作成しない。

### 1-3. ID・日付・更新に関する共通規則

- 公開APIのIDは文字列として扱う（DBの主キー型は `bigint`）。画面ではIDの内部形式を解析しない。**APIのIDを数値型として送らない**（桁数による精度損失を避ける）。
- 期限の計算基準は**日本時間（Asia/Tokyo）の日付**とする。期限切れ＝基準日より前。期限当日は**期限切れと扱わず**、翌日から期限切れとする。画面上のバッジ文言や色は画面設計で定める。
- 「1か月以内」は**基準日から暦上の1か月先まで（当日含む）**とする。単なる30日換算と混同しない。
- 空文字・未入力・nullは同一と扱わない。`PATCH` では**省略＝変更なし**、**明示的null＝値のクリア（許可された項目だけ）**。
- 他家庭のリソースIDを指定した場合は、存在しないIDと同じ **404 `RESOURCE_NOT_FOUND`** を返し、他家庭に存在するかどうかを知らせない。`403` はリソース存在の秘匿と無関係な機能権限不足などに限定する。DB検索時も家庭で絞る。

## 2. エンドポイント一覧

公開APIの窓口を示す。各詳細節と§11で接続契約と確認待ちを区別し、設計上の責務は§9を参照する。

| 分野 | Method | Path | 役割 | 対応箇所 |
| --- | --- | --- | --- | --- |
| 初期化 | POST | `/v1/me/bootstrap` | ユーザー・家庭の冪等初期化 | FR-001 |
| 初期化 | GET | `/v1/me` | 初期設定状態・家庭取得 | UI-004 |
| 家族 | GET | `/v1/family` | 家族条件取得 | FR-007／UI-004 |
| 家族 | PUT | `/v1/family` | 家族条件の保存・更新 | FR-007／UI-004 |
| マスター | GET | `/v1/food-tags` | 苦手な食材・味付けの候補 | UI-004／§5-2 |
| 在庫 | GET | `/v1/stocks` | 在庫一覧（期限順） | FR-005／UI-005 |
| 在庫 | POST | `/v1/stocks` | 手入力・写真確定・ひな形共通登録 | FR-002〜004／UI-006,007 |
| 在庫 | GET | `/v1/stocks/{id}` | 在庫詳細 | FR-006／UI-006 |
| 在庫 | PATCH | `/v1/stocks/{id}` | 在庫修正・残量更新 | FR-006／UI-006 |
| 在庫 | DELETE | `/v1/stocks/{id}` | 在庫削除 | FR-006／UI-006 |
| 用途タグ | GET | `/v1/stock-tags` | 家庭内タグ・使用在庫件数 | UI-005,006／§3-6 |
| マスター | GET | `/v1/stock-templates` | ひな形食品一覧 | FR-004／UI-006 |
| マスター | GET | `/v1/stock-options` | 大小分類・単位・場所等の選択肢 | FR-002／UI-006 |
| AI分類 | POST | `/v1/stock-classifications` | 手入力の小分類候補AI提案。MVP必要性・完全契約は§4-3・§11で確認 | FR-002／UI-006 |
| AI写真 | POST | `/v1/stocks/scan` | 表裏の写真から入力候補を返す | FR-003／UI-007 |
| 献立 | POST | `/v1/meal-suggestions` | 今日のごはん（最大3件） | FR-008,009／UI-008 |
| 献立 | POST | `/v1/meal-plans` | 3日分・最大9食 | FR-011,012／UI-009 |
| 献立 | GET | `/v1/meal-suggestions` | 保存済みの今日のごはん | UI-008／§7-4 |
| 献立 | GET | `/v1/meal-plans?mode=normal` | モード別の保存済み3日分 | UI-009／§7-4 |
| レシピ | GET | `/v1/recipes/{id}` | マスター詳細。suggestion_id指定時は提案文脈を照合 | UI-010／§7-5 |
| 買い物 | GET | `/v1/shopping-lists?days=3` | 保存済みの備蓄計算結果を取得 | FR-014／UI-013 |
| 買い物 | POST | `/v1/shopping-lists` | 明示的な計算・再計算・保存 | FR-014／UI-013 |
| 調理確定 | POST | `/v1/recipes/{id}/complete` | 「作った」確定・減算 | FR-010／UI-010 |
| 決済 | GET | `/v1/billing/plans` | 表示可能なプラン | FR-013／UI-011 |
| 決済 | GET | `/v1/billing/subscription` | 現在の利用権限・決済状態 | FR-013／UI-011,012 |
| 決済 | POST | `/v1/billing/checkout-sessions` | Checkout開始 | FR-013／UI-011 |
| 決済 | POST | `/v1/billing/checkout-sessions/{session_id}/sync` | 決済結果をStripeへ照会・反映 | UI-012／§8 |
| 決済 | POST | `/v1/billing/portal-sessions` | 認証家庭のStripe解約画面を取得 | UI-011／§8-3 |
| 決済 | POST | `/v1/billing/subscription/sync` | Stripeの現在契約を照会・反映 | UI-011／§8-3 |
| 決済 | POST | `/v1/billing/subscription/resume` | 解約予約を取り消して契約を反映 | UI-011／§8-3 |
| 決済 | POST | `/v1/billing/webhook` | Stripe署名検証・イベント処理 | FR-013／§8 |
| 利用状況 | GET | `/v1/billing/usage` | 写真・レシピの表示用利用数・残数 | UI-011／§8 |

契約状態は`GET /v1/billing/subscription`で取得する。決済後のsyncとWebhookはサーバーがStripeの結果を確認する経路であり、成功画面への遷移を支払済みの根拠にしない（§8）。

## 3. 在庫管理API

### 3-1. 共通項目

| 項目名 | 型／説明 | 補足 |
| --- | --- | --- |
| `id` | string：在庫ID（DB設計では `bigint`、APIでは数字の文字列） | |
| `version` | integer：競合検知用の更新版。更新成功ごとに増加 | |
| `name` | string：商品名（画面設計：1〜50文字） |  |
| `quantity_type` | `count` または `bulk` |  |
| `quantity` | integer（画面設計：0〜999）・数管理のみ |  |
| `unit_code` | string：単位コード（缶・本等）・数管理のみ |  |
| `remaining_level` | `full`／`half`／`low`／`empty`・大袋のみ |  |
| `content_amount` | number または null：1包装あたりの内容量（水2000など） | 任意入力。0より大きく999999.99以下、小数2桁まで |
| `content_unit` | `g`／`ml` または null：内容量の単位 | 任意入力 |
| `expires_on` | string（`YYYY-MM-DD`）またはnull：期限日 | NULLは数量0／大袋emptyのみ（下記） |
| `expiry_precision` | `day`／`month`／null：入力時の精度 | 日付ありなら必須。期限なしならnull |
| `expiry_type` | `best_before`／`use_by`／`estimated`／null（賞味／消費／目安／不明） | 目安日は利用者が入力・確認する |
| `category_major_code` | string：大分類コード | 登録時必須。自由入力でも `"other"` を指定 |
| `category_major_custom` | string または null：大分類「そのほか」で自由入力された表示文字列 | `other` の場合のみ |
| `category_minor_code` | string または null：小分類コード | 小分類未判定でも保存可能 |
| `storage_location_code` | string または null：保管場所 | 未登録時はnull |
| `tags` | array of string：家庭固有の用途タグ名（先頭の#なし） | Stock応答では必須・null不可、なしは[]。入力は§3-6 |

**条件付き入力**

- `count`：`quantity` と `unit_code` が必須、`remaining_level` は送れない。
- `bulk`：`remaining_level` が必須、`quantity`・`unit_code` は送れない。
- 大袋は新規POSTでも`full`／`half`／`low`／`empty`を許可する（DB設計§4-5）。
- **更新後全体の期限制約**：`count`の数量0、または`bulk`の`empty`なら期限なしを許可する。期限ありのまま0／emptyを保持することもできる。数量1以上／残量ありでは`expires_on`と`expiry_precision`が必須で、`expiry_type`はnull可。
- 期限なしは`expires_on`・`expiry_precision`・`expiry_type`が**すべてnull**。日付なしなのに精度・種別だけがある状態や、日付ありなのに精度nullの状態は422。期限種類だけnullの日付あり在庫は有効。
- `expiry_precision: month` の**保存後の `expires_on` は必ず対象月の月末日**とする。`expiry_precision: month` で月末以外の日が指定された場合は **422** とする（サーバーによる暗黙の書き換えは行わない）。画面表示は年月に戻す。
- **大分類「そのほか」**：`category_major_code: "other"`では、所属の正しい既定小分類または自由分類名の少なくとも一方を指定する。既定小分類ありなら`category_major_custom`はnull可・POST省略可。小分類なしなら空白のみでない1〜20文字の自由分類名が必要で、両方なしは422 `VALIDATION_ERROR`。両方に有効な値がある場合も許可する。他の大分類では自由分類名はnullとし、POSTではキーを明示する。小分類の大分類への所属をDBマスターで検証する。自由分類名をサーバーで自動生成しない。応答では3項目のキーを常に返し、自由分類名があれば画面は優先表示する。小分類nullの在庫を大分類だけでレシピに自動照合しない。
- `content_amount` と `content_unit` はセットで指定する任意項目とし、未入力の場合は両方とも `null` を返す。片方のみ入力した場合は **422**。ひな形が内容量を持つ場合は初期値として返し、利用者の確認・修正後に保存する。ひな形の内容量が未登録なら `null` を返す。
- `content_amount` はDBの `numeric(8,2)` に合わせて **0より大きく999999.99以下、小数2桁まで**とする。小数3桁以上は**丸めずに422 `VALIDATION_ERROR`**とし、範囲外も422にする。`0`・`-1`・`1000000`・`70.125` は受け付けない。不明・未入力は `null` とし、0で代用しない。
- **数の管理と調理時の換算は別問題**。1缶を何gとして換算するか等は包装別に必要。水は「10本」だけでは容量を計算できない。換算情報がないときに必要量や不足量を `0` として返さない。
- 大袋の `half` から残りgを逆算しない。数量が厳密に必要なレシピ計算では **`unknown`／要確認** と扱う。
- 整数個数を小数の残量に読み替えず、内容量の登録から端数減算を推測しない。缶・本・パック・個・袋・食（`can`・`bottle`・`pack`・`piece`・`bag`・`meal`）は人数換算後の必要量を保持して物理消費を整数切り上げ・開封残量持越しなし、大袋は手動の段階残量更新（§7-2・7-6）。その他の包装の残量表現・換算は未定。

### 3-2. POST `/v1/stocks`

**リクエスト例（数管理）**

```json
{
  "name": "ツナ缶（油漬）",
  "quantity_type": "count",
  "quantity": 3,
  "unit_code": "can",
  "content_amount": 70,
  "content_unit": "g",
  "expires_on": "2027-07-31",
  "expiry_precision": "month",
  "expiry_type": "best_before",
  "category_major_code": "fish",
  "category_major_custom": null,
  "category_minor_code": "canned_fish_in_oil",
  "storage_location_code": null
}
```

**201レスポンス例**：

```json
{
  "id": "101",
  "version": 1,
  "input_method": "manual",
  "template_id": null,
  "name": "ツナ缶（油漬）",
  "quantity_type": "count",
  "quantity": 3,
  "unit_code": "can",
  "remaining_level": null,
  "content_amount": 70,
  "content_unit": "g",
  "expires_on": "2027-07-31",
  "expiry_precision": "month",
  "expiry_type": "best_before",
  "category_major_code": "fish",
  "category_major_custom": null,
  "category_minor_code": "canned_fish_in_oil",
  "storage_location_code": null,
  "tags": []
}
```

**期限種類・自由入力分類の契約**：`expiry_type` は賞味期限=`best_before`、消費期限=`use_by`、目安=`estimated`、未選択／不明=`null` とし、登録時に指定された値を保存して201・一覧・詳細・PATCH後のStockで再表示できるよう返す。`category_major_custom` は他の大分類では `null`、大分類=`other`では§3-1の条件により入力文字列またはnullとする。登録時の`expiry_type`は明示必須、`category_major_custom`の省略は`other`の場合だけ許容し、すべてのStock応答では両キーを常に含める（値はnull可）。既存データの移行はDB側で管理し、APIのレスポンスでは値がない場合もキーを省略せず `null` を返す。

**お米の目安の期限（DB設計v1.4 §4-5）**：画面で「精米から約1か月」と案内し、**利用者が目安日を入力・確認して**`expires_on`と`expiry_type: "estimated"`を送る。表示文言は「推奨される食べきり目安」とし、賞味／消費期限と区別する。残量のある米は日付・精度を必須とし、日精度は入力された日、月精度は§3-1の月末日を保存する。数量0／emptyで期限なしにする場合は、estimatedを残さず期限3項目をnullとする。精米年月しか分からない場合にAPIが日を補ったり、精米日から自動計算したりしない。自動計算はMVP後とする。

**目安日を入力・確認した登録例**：

```json
{
  "name": "米",
  "quantity_type": "count",
  "quantity": 1,
  "unit_code": "bag",
  "expires_on": "2027-07-15",
  "expiry_precision": "day",
  "expiry_type": "estimated",
  "category_major_code": "staple",
  "category_major_custom": null,
  "category_minor_code": "rice"
}
```

写真認識・手入力・ひな形選択からの保存は**共通のPOST**に集約。家庭IDは送らない。過去の期限も入力ミスの可能性があるため、APIでは一律拒否せず受理する。画面での注意表示は画面設計に従う。

**登録方法・ひな形ID**：登録元を`input_method`、利用したひな形を`template_id`として記録する。

| API項目 | 値・意味 | DBとの対応 |
| --- | --- | --- |
| `input_method` | `manual`（手入力）／`template`（ひな形）／`photo`（写真候補の確認後） | `stock_items.input_method`。DBの既定値は `manual` |
| `template_id` | 利用したひな形のID。共通規則に従い数字の文字列で表す | `stock_items.item_template_id`（bigint）から `item_templates.id` を参照。取得元は `GET /v1/stock-templates` の `template_id` |

**① POSTの入力条件**：

| 項目 | 省略 | 明示的null | 値を指定した場合 |
| --- | --- | --- | --- |
| `input_method` | `manual`を採用 | 422 | 文字列の`manual`／`template`／`photo`のみ許可。空文字・不正値・文字列以外は422 |
| `template_id` | `template`の場合は422。それ以外はDBへNULLを保存 | `template`の場合は422。それ以外は許可 | `template`の場合のみ許可し、②の形式・存在確認を行う。`manual`／`photo`では422 |

| `input_method`（省略時の補完後） | `template_id`省略／null | 有効な`template_id`を指定 |
| --- | --- | --- |
| `manual` | 許可 | 422 |
| `template` | 422 | 許可 |
| `photo` | 許可 | 422 |

`input_method`省略・`template_id`ありの場合も、`manual`との不正な組み合わせとして422とする。IDから`template`を推測したり、不整合なIDを黙って破棄したりしない。

**② ひな形IDの検証・エラー**：

- `template_id`に値を指定する場合は、半角数字のみの文字列（`[0-9]+`）で、数値として **1以上9223372036854775807以下**（PostgreSQLのbigint範囲内）とする。JSON数値・文字列以外・非数字・空文字・0・負数・範囲外は422。数値型から文字列への自動変換はしない。
- 形式・範囲が正しくても、存在しない／削除済みのひな形IDは422とする。POST本文の参照値の検証エラーであり、在庫IDをURLで指定する際の404とは分ける。
- ①②の違反はすべて **HTTP 422／`VALIDATION_ERROR`** とし、§10の共通エラー形式を使用する。`input_method`自体の違反は`details[].field: "input_method"`、`template_id`の欠落・形式・範囲・不存在／削除済み・不正な組み合わせは`details[].field: "template_id"`で対象項目を示す。この項目別エラー契約は、他のモデル全体エラーのフィールド割り当てまで確定するものではない。

**③ 共通Stock応答の追加**：POSTの201、一覧GETの`items[]`、詳細GET、PATCH成功時の共通Stock応答に、次のキーを省略せず返す。上記201例にもこの契約を反映している。

| 項目 | JSON型・値 | キー・null | DBとの対応 |
| --- | --- | --- | --- |
| `input_method` | string（`manual`／`template`／`photo`） | 必須・null不可 | `stock_items.input_method`を返す |
| `template_id` | string（数字の文字列）またはnull | 必須・null可 | `stock_items.item_template_id`を文字列化。DBがNULLならnull |

DB設計v1.4 §4-5の`ON DELETE SET NULL`により、登録元のひな形が後から削除されると、既存Stockは`input_method: "template"`・`template_id: null`になり得る。この組み合わせは**応答では許容**し、`input_method`を`manual`へ書き換えない。新規POSTの`template`には有効なIDを要求する①②と、保存後のStock応答の条件を分ける。PATCH応答への追加を、PATCHリクエストで両項目を変更できるという契約変更と混同しない。

**④ 登録経路の切替仕様**：

- 採用したひな形・写真候補の**内容を編集・一部削除しただけ**では、元の`input_method: "template"`／`"photo"`を維持する。
- **候補を破棄して手入力に切り替える明示的な操作**（画面案：「候補を消して手で入れる」ボタン）を行った場合に`input_method: "manual"`へ変更する。単に入力欄の値を編集・削除しただけでは`manual`へ変更しない。
- ひな形候補を破棄して手入力へ切り替えた場合、`template_id`もクリアし、①に沿って省略またはnullとする。
- **ひな形と写真を両方利用した場合**は、最後に**採用した候補**の経路を使う。写真を後から採用したら`input_method: "photo"`かつ`template_id: null`、ひな形を後から採用したら`input_method: "template"`かつそのひな形の`template_id`とする。単に候補を閲覧しただけで登録経路を変更しない。

**期限なし登録**：`expires_on`は省略せず送る。期限なしなら期限3項目を明示的にnullにする。日付ありのPOSTでは`expiry_precision`省略時は`day`、`expiry_type`は値またはnullを明示する（必須キー）。期限なしにするため仮の日付や期限種別を補完しない。

```json
{
  "name": "未購入の備蓄品",
  "quantity_type": "count",
  "quantity": 0,
  "unit_code": "bag",
  "expires_on": null,
  "expiry_precision": null,
  "expiry_type": null,
  "category_major_code": "staple",
  "category_major_custom": null,
  "category_minor_code": "dried_noodles"
}
```

ひな形から数量0で保存する際も、確認後にこの共通POSTの期限制約へ変換する。`input_method`・`template_id`の省略・null条件は①〜④に従う。

**大袋登録例**（管理方法別に入力項目を分離）：

```json
{
  "name": "パスタ",
  "quantity_type": "bulk",
  "remaining_level": "full",
  "expires_on": "2027-08-31",
  "expiry_precision": "month",
  "expiry_type": null,
  "category_major_code": "staple",
  "category_major_custom": null,
  "category_minor_code": "dried_noodles",
  "storage_location_code": null
}
```

**自由入力分類の登録例（分類表現のみ抜粋）**：`{"category_major_code": "other", "category_major_custom": "非常食セット", "category_minor_code": null}`。一覧・詳細・201レスポンスでもこの3項目をそのまま返す。大分類otherでは有効な小分類・自由分類名の少なくとも一方が必要であり、排他的な二者択一ではない。小分類なしのジャム等のひな形では、画面がひな形名を自由分類名の初期値にし、利用者が確認・修正して送る。

### 3-3. GET `/v1/stocks`・GET `/v1/stocks/{id}`

- `GET /v1/stocks` → `200 {"items": [Stock, ...]}`、期限ありを日付昇順・同日ID昇順、期限NULLを最後にID昇順で返す。同商品でも期限違いは別行。空の場合は `{"items": []}`。**数量0・大袋`empty`も自動削除せず一覧へ残し、利用者の明示的なDELETEでのみ削除する**。期限切れの在庫も一覧へ残す。
- `GET /v1/stocks/{id}` → `200 Stock`。いずれも家庭スコープ限定。
- `Stock` は §3-2の201レスポンスと同じ構造。`null` の場所は画面で「未登録」と表示。
- `input_method`・`template_id`はすべてのStockに含める。ひな形削除後の`template_id: null`の扱いは§3-2③を参照。
- `expiry_type: "estimated"`も値を変えず、一覧・詳細の両方で返す契約とする。入力条件は§3-2を参照。
- 在庫CRUDのURL IDは、`abc`・負号等の非数字なら共通422 `VALIDATION_ERROR`（`details[].field: "stock_id"`）。数字だけでも0・DB bigint範囲外など存在し得ない値は404 `RESOURCE_NOT_FOUND`。先頭0付きの数字は同じ数値IDとして照合する。家庭スコープは変えない。レシピ詳細の先頭0禁止（§7-5）と同一の入力規則とは扱わない。
- **期限切れは赤色と期限日で知らせる**。期限当日は期限切れではなく、翌日から期限切れと扱う。食べるか処分するかは利用者が判断する。±ボタンのUI詳細は画面設計で定める。一覧の絞り込み・ページングをAPIでサポートする場合は、そのクエリとレスポンスを別途本書に追記する（現時点では定義しない）。

### 3-4. PATCH `/v1/stocks/{id}`・DELETE `/v1/stocks/{id}`

**PATCH例**：

```json
{
  "expected_version": 1,
  "quantity": 2
}
```

- `expected_version` とDBの現在版が違えば**409 Conflict**。一致すれば変更して `version` を増やし、更新後Stockを返す。
- 成功時のStockには`input_method`・`template_id`・`tags`を返す（§3-2③・§3-6）。登録経路2項目をPATCHへ送ると余分な入力として422。タグ変更でも`expected_version`を照合し、成功時の増分は1。
- **省略**＝変更なし。`storage_location_code: null`、`category_minor_code: null`、`content_amount: null` と `content_unit: null` の組など、**クリア可能項目**だけnullを認める。`name: null`、`quantity_type: null`、管理方式が `count` のときの `quantity: null` 等は422。変更後のStock全体が§3-1の条件付き入力を満たす必要がある。
- `expiry_type`は`best_before`／`use_by`／`estimated`へ変更でき、明示的nullでクリアする。省略時は既存の`estimated`を含めて保持する。日付は自動計算せず、既存の`expires_on`と`expiry_precision`を含む更新後全体を検証する。期限をクリアする場合は数量0／大袋emptyを前提に、期限3項目をすべて明示的nullで送る。成功時は`version`を増やし、更新後Stockに期限種別を含める（期限の入力条件は§3-1）。
- 管理方法（`count`↔`bulk`）を変える場合は、変更後の必須項目を全て送る。移行時に旧管理方式のフィールドはクリアし、レスポンスではnullを返す。API仕様として `count`↔`bulk` の変更を許可する。**例：`count` → `bulk` のPATCHは `{"expected_version": 2, "quantity_type": "bulk", "remaining_level": "half"}`。成功後の `quantity`・`unit_code` はnull。** ただし画面に操作を設けるかは画面設計で確認する。
- 数量0／大袋emptyへの変更だけでは既存期限を消さない。期限3項目の省略は保持。数量／残量と期限3項目nullを**1回のPATCH**で同時更新でき、成功時のversion増分は1。
- 日付・精度の片方だけのクリアは422。`expiry_type`だけのnullクリアは日付ありでも許可する。無期限在庫の再購入（数量1以上／残量あり）には日付と精度を送る。種別はnullのままでもよい。
- `count`↔`bulk`切替でも、更新後全体の数量・残量・期限を検証する。期限NULLのまま残量ありへ変える操作は422。

**期限の同時クリア例**：

```json
{"expected_version": 1, "quantity": 0, "expires_on": null, "expiry_precision": null, "expiry_type": null}
```

**無期限在庫の再購入例**：

```json
{"expected_version": 2, "quantity": 1, "expires_on": "2027-08-31", "expiry_precision": "month", "expiry_type": null}
```

期限あり／なしにかかわらず認証・家庭間分離・不存在404・version競合409を維持する。
- DELETEは画面で削除確認後に実行し、成功時は **204 No Content**。対象が存在しない、または他家庭のデータなら **404**。通常のDELETEでは `expected_version` は要求しない。DB削除方式はDB設計を参照する。
- **重要**：通常の手動修正と、「作った」ことによる複数在庫の一括減算は別の処理とする。

### 3-5. 数量・単位の取扱規則

- `quantity`（包装個数）とレシピの使用量（g・mLなど）は別の値。公開APIでは**単位・換算できるか・不足量**を区別して返す。
- 換算情報がない場合、必要量・不足量を `0` と偽って返さず、**計算不能／要確認**として扱う。
- 缶・本・パック・個・袋・食（`can`・`bottle`・`pack`・`piece`・`bag`・`meal`）の整数消費、大袋の手動残量更新・減算後応答は§7-6に従う。段階残量からg等へ変換する仕様や他包装の端数換算は未定。DB内部構造はDB設計を参照する。

### 3-6. 用途タグ

家庭ごとの用途タグは`stock_tags`・`stock_item_tags`（DB設計§4-5b・4-5c）で管理する。食材の苦手タグ・小分類・備蓄グループとは別物で、レシピ照合・期限判定に使わない。家庭は認証UIDから特定し、他家庭のタグ／在庫を結び付けない。

**Stockと入力の契約**：

| 対象 | `tags`の型・省略・null | 動作 |
| --- | --- | --- |
| POST `/v1/stocks` | 任意のstring配列。省略時[]、null不可 | タグなし登録は無料。1件以上の付与には共通有料判定を使う |
| PATCH `/v1/stocks/{id}` | 省略は変更なし、配列は全置換、[]は全解除、nullは422 | `expected_version`必須。タグだけの更新でもversionを1増やす |
| POST・一覧GET・詳細GET・PATCHのStock | 必須のstring配列・null不可 | `#`なしの名前、なしは[]。タグの作成ID昇順。無料でも既存タグを返す |

- 入力は名前の前後空白を取り、先頭の`#`または`＃`を1つ除去して再び前後空白を取る。正規化後の名前が空・20文字超・さらに先頭に#／＃あり・制御文字ありなら422 `VALIDATION_ERROR`。名前以外の型を受け付けない。要素のエラーは`details[].field: "tags[0]"`等で示す。
- 正規化後の同じ名前は最初の出現を残して1つにし、その後で在庫あたり**5個**の上限を検証する。家庭の保存済みタグは未使用分も含め**50個**まで。上限違反は422、家庭上限の項目パスは`tags`。
- 既存名は同じ家庭内で再利用し、新規名だけ作成する。在庫から外したタグをマスターから削除せず、再利用候補に残す。家庭をロックして上限を検証し、在庫更新・タグ作成・紐付けを同一トランザクションで扱う。失敗時にタグだけ残さない。
- **閲覧・絞り込みは無料、付与・解除・変更だけ有料機能**。Backendで§8の`paid_features_enabled`を確認し、不可なら403 `PAID_FEATURE_REQUIRED`。正規化後の名前集合が同じなら順番だけの違い等はタグ変更とみなさず、有料判定で他の在庫項目の更新を妨げない。認証・version・他項目の検証は省略しない。
- 絞り込みは取得済みStockの`tags`で行える。公開GETに未定義のタグ検索queryや独立したタグ作成／削除APIは追加しない。

**GET `/v1/stock-tags`**：Firebase認証・家庭初期化必須。有料認可は不要。家庭内タグを作成ID昇順に取得し、未使用タグも返す。

```json
{
  "items": [
    {"id": "501", "name": "体調が悪いとき用", "stock_count": 2},
    {"id": "502", "name": "子ども用", "stock_count": 0}
  ]
}
```

`items: array`、各要素の`id: string`（数字文字列）・`name: string`（1〜20文字）・`stock_count: integer`（そのタグに紐づく在庫行数、0以上）は必須・null不可。0個のタグは200 `{"items": []}`。未使用は削除や取得失敗を意味しない。認証401／503・家庭未初期化404・DB障害500は§10に従う。

## 4. 在庫登録補助API・分類マスター

### 4-1. GET `/v1/stock-options`

**認証・家庭初期化**：Firebase認証必須・家庭初期化不要。家庭未初期化を理由に404 `ACCOUNT_NOT_INITIALIZED`を返さず、家庭レコードの取得・作成も行わない。

**レスポンス例（コード・表示名分離）**：

```json
{
  "major_categories": [{"code": "fish", "label": "魚"}],
  "minor_categories": [{"code": "canned_fish_in_oil", "major_code": "fish", "label": "魚の缶詰(油漬)"}],
  "units": [{"code": "can", "label": "缶"}],
  "storage_locations": [{"code": "pantry", "label": "パントリー"}]
}
```

選択肢の一覧は分類マスターを参照する。**各`code`はAPIとDB間で共有する識別値で、表示文字列の`label`と混同しない**。小分類は`major_code`で所属する大分類を判別する。**初期マスターは大分類11種類・小分類40種類**。名称・コード・大分類との対応は**DB設計v1.4 §4-6・4-7**を正とし、API側に別の固定マスターを重複管理しない。`GET /v1/stock-options`はDBに登録されたマスターを返し、分類数を固定しない。DBの`name`を`label`に変換し、各配列は`sort_order`、同順位では`id`の昇順で返す。例は抜粋であり、全40種類の一覧ではない。

**分類コード**：分類・単位はこのAPIが返すDBマスターのコードを使用する。画面に固定列挙せず、旧コードを推測で現行分類へ置換しない。小分類が未判定の在庫はnullを保持し、利用者が選択肢から分類を確認する。

大分類`baby`（ミルク・離乳食(0〜2歳)）と、保管場所の冷蔵庫・冷凍庫を含む。保管場所は任意で、未登録は`null`。小分類が未判定でも在庫登録・編集は許可するが、**その在庫はレシピ提案時の材料照合には使わない**（§7-2）。ミルクは本・個、離乳食は食を登録単位とし、不足食数の計算基準は引き続き未決定。

大分類`drinks`のうち、3日分の水備蓄目安へ算入するのは小分類`drinking_water`のみ。`tea_and_drinks`（お茶・飲み物）は算入しない（DB設計v1.4 §4-7・4-10c）。

**エラー・未確認事項**：401 `UNAUTHORIZED`、503 `AUTH_SERVICE_UNAVAILABLE`、内部情報を含めない500 `INTERNAL_SERVER_ERROR`は§10の共通形式を使う。DB取得失敗を空配列や固定の選択肢で置き換えない。正常にDBを取得できたがマスターが未投入の場合の公開API上の扱いは、関係者との確認事項として残す。

### 4-2. GET `/v1/stock-templates`

DB設計v1.4 §4-10の`item_templates`から、登録フォームの初期値を取得する。DBの`quantity_type`は管理方式を表す定義済みの項目であり、本レスポンスにも`count`／`bulk`として含める。

**認証**：Firebase IDトークンの検証を必須とする（§1-1）。

**家庭初期化**：共有マスターとして、認証・初期化条件は§4-1と同じ。

**ひな形の利用範囲**：

- 現行の対象は共通マスター。将来、家庭固有のひな形を提供する場合は家庭初期化を必須とし、認証で特定した家庭へアクセスを限定する。
- ひな形選択から在庫0で登録する場合も、取得APIは期限を生成せず、フォームで数量・残量と合わせて§3の期限3項目nullの契約へ変換する。

**正常レスポンス：200 OK**

```json
{
  "items": [
    {
      "template_id": "501",
      "name": "食品A",
      "is_recommended": true,
      "category_major_code": "staple",
      "category_minor_code": "dried_noodles",
      "stockpile_group_code": "staple",
      "stockpile_group_name": "主食",
      "quantity_type": "count",
      "unit_code": "bag",
      "content_amount": null,
      "content_unit": null
    }
  ]
}
```

**レスポンスの型・必須条件**：以下のキーはすべて必須。NULL許容の項目も省略せず、値が未登録なら`null`を返す。

| 項目 | JSON型・値 | キー | null許容 | DBとの対応・条件 |
| --- | --- | --- | --- | --- |
| `items` | array（各要素は以下のobject） | 必須 | 不可 | DBから取得したひな形一覧。0件なら空配列 |
| `items[].template_id` | string（数字の文字列） | 必須 | 不可 | `item_templates.id`（bigint）を文字列化。数値型で返さない（§1-3） |
| `items[].name` | string（DBはvarchar(50)） | 必須 | 不可 | `item_templates.name` |
| `items[].category_major_code` | string | 必須 | 不可 | `category_id`に対応する大分類の`code` |
| `items[].category_minor_code` | string または null | 必須 | 可 | `subcategory_id`に対応する小分類の`code`。未登録はnull |
| `items[].stockpile_group_code` | string または null | 必須 | 可 | 小分類の`stockpile_group_code` |
| `items[].stockpile_group_name` | string または null | 必須 | 可 | グループコードでLEFT JOINした`stockpile_groups.name` |
| `items[].is_recommended` | boolean | 必須 | 不可 | `item_templates.is_recommended`。おすすめ対象をAPIに固定しない |
| `items[].quantity_type` | string（`count`／`bulk`） | 必須 | 不可 | `item_templates.quantity_type`。単位の有無から管理方式を推測しない |
| `items[].unit_code` | string または null | 必須 | 可 | `unit_id`に対応する単位の`code`。未登録はnull |
| `items[].content_amount` | number または null | 必須 | 可 | `numeric(8,2)`をJSON数値として返す。入力する値の範囲・小数桁数は§3-1と同じ |
| `items[].content_unit` | string（`g`／`ml`）または null | 必須 | 可 | `item_templates.content_unit`。内容量とセットで返す |

- `content_amount`・`content_unit`は両方に値があるか、両方ともnull。未登録の内容量を0で代用しない。
- ひな形0件時は **200 `{"items": []}`** とする。正常な0件とDB取得失敗を区別し、障害を空配列で隠さない。

**選択後の登録フロー**：

- ひな形選択時の管理方式は`quantity_type`、単位は`unit_code`を初期値の取得元とする。商品名・分類・単位・内容量もフォームへ反映し、利用者が確認・修正してから保存する。ひな形を選択しただけでは在庫を作成しない（要件FR-004）。
- 数量・期限、大袋の残量など、ひな形が持たない情報はフォームで入力・確認する。期限なしを選ぶ場合も§3の条件に従う。修正後の値を`POST /v1/stocks`へ送る。POSTの`count`では数量・単位が必須、`bulk`では残量が必須で数量・単位は送信しない（nullでも不可）。GETのnullableな初期値と、POSTの条件付き入力を混同しない（§3-1）。
- 登録元を記録する`template_id`とDBの`item_template_id`の対応、`input_method`を含む入力・応答条件は§3-2を参照する。

**共通エラー**：401 `UNAUTHORIZED`、503 `AUTH_SERVICE_UNAVAILABLE`、内部情報を含めない500 `INTERNAL_SERVER_ERROR`は§10の形式を使う。家庭未初期化のみを理由とする404を返さない条件も、上記に従う。

**表示順・件数**：ひな形の`sort_order`、同順位では`id`の昇順。ひな形総数やおすすめ件数は固定せず、マスターを参照する。

**備蓄グループ**：小分類と`stockpile_groups`をLEFT JOINして取得する。小分類なし・グループ未設定なら**両方nullで省略しない**。分類対応・名称をハードコードせず、マスター更新を反映する。グループなしを「そのほか」に表示するのはフロントの責務。既存項目・並び順・認証・エラーは変更しない。これは備蓄グループであり、食材の苦手タググループ（§5）や家庭の用途タグ（§3-6）とは別物である。

### 4-3. POST `/v1/stock-classifications`

手入力時に**商品名＋大分類**から小分類候補をAIが返す接続案。写真読み取りとは別APIで、**自動保存しない**。以下は既存の候補JSONを保持したもので、MVPで必要とする範囲、認証・入力制約・完全な応答／エラー契約は§11で確認する。公開済みの確定契約として画面の登録処理を依存させない。

```json
{
  "name": "ツナ缶（油漬）",
  "category_major_code": "fish"
}
```

**200レスポンス（候補あり）**：

```json
{
  "status": "suggested",
  "candidates": [
    {"category_minor_code": "canned_fish_in_oil", "label": "魚の缶詰(油漬)"}
  ]
}
```

**200レスポンス（判定不能）**：

```json
{
  "status": "unknown",
  "candidates": [],
  "message": "小分類を判定できませんでした。手動で選択してください"
}
```

AIがマスター外の小分類コードを返した場合、その候補は**除外**する。有効な候補が残らなければ上記の `200 {"status":"unknown", "candidates":[] ...}` を返す。AI通信失敗・不正なAI応答そのものは `unknown` と混同せず、共通エラー形式の **502（`AI_SERVICE_UNAVAILABLE` または `AI_OUTPUT_INVALID`）** で返す。

## 5. 家族設定API

### 5-1. GET `/v1/family`・PUT `/v1/family`

家族条件と統合した`dislikes`を取得・保存する。旧`disliked_ingredients`／`disliked_flavors`の文字列配列は使用しない。

Firebase認証・家庭初期化必須。家庭は認証UIDから決め、未初期化は404 `ACCOUNT_NOT_INITIALIZED`。別家庭のIDと不存在IDは404 `RESOURCE_NOT_FOUND`で区別せず、該当メンバーを開示しない。

**PUTリクエスト例**（ID・タグ名は説明用。候補コードは実際のマスターから取得する）：

```json
{
  "cooking_time_minutes": 20,
  "members": [
    {
      "member_id": "401",
      "nickname": "おとな1",
      "age_group": "adult",
      "dislikes": []
    },
    {
      "member_id": null,
      "nickname": null,
      "age_group": "preschool",
      "dislikes": [
        {"kind": "ingredient", "name": "自由入力の食材", "tag_code": null, "group_code": null}
      ]
    }
  ]
}
```

| 項目 | 型・条件 | 省略・null／更新の意味 |
| --- | --- | --- |
| `cooking_time_minutes` | integer、10／20／30 | PUTでは必須・null不可。GET初期状態のみnull |
| `members` | array、1〜10人 | PUTでは必須。0人・11人以上は422 |
| `members[].member_id` | 正の数字文字列、bigint上限以内 | 値ありは既存更新。null／省略は追加。先頭0・空白・末尾改行・JSON数値は422 |
| `members[].nickname` | string（10文字以内）またはnull | 省略／空白のみはnull、前後空白を除去。料理提案の画面には名前を出さない |
| `members[].age_group` | `adult`／`elementary`／`preschool`／`infant` | 必須。通常食係数は1.0／0.8／0.8／0.0 |
| `members[].dislikes` | §5-2のobject配列、1人あたり入力50件まで | 省略時空配列、null不可。統合前の配列長で検証し、51件以上は422 |

- PUTは**送った一覧で全件置換**。既存の`member_id`は維持し、null／省略は採番、送らなかった既存メンバーは削除する。同じ既存IDの重複は422。毎回全員を削除・採番し直さない。
- 正しい形式でも別家庭・削除済みの`member_id`ならPUT全体を404とし、部分保存しない。形式不正は422。同一家庭の更新は直列化し、置換処理全体を同一トランザクションで行う。
- `family_setup_complete`は**調理時間あり、かつ家族1人以上**。GET／PUTおよびGET `/v1/me`で同じ条件を用いる。
- 未登録のGETは200 `{"cooking_time_minutes": null, "members": [], "family_setup_complete": false}`。家庭未初期化の404と分ける。

**GET／PUTの200共通応答例**：PUTで追加したメンバーにはサーバー採番済みIDを返す。nullableキーも省略しない。

```json
{
  "cooking_time_minutes": 20,
  "members": [
    {"member_id": "401", "nickname": "おとな1", "age_group": "adult", "dislikes": []},
    {
      "member_id": "402", "nickname": null, "age_group": "preschool",
      "dislikes": [{"kind": "ingredient", "name": "自由入力の食材", "tag_code": null, "group_code": null}]
    }
  ],
  "family_setup_complete": true
}
```

`infant`は通常の主／代替料理割当の対象外。水の目安では実人数1人として扱う。家族削除で`meal_plan_alternative_members`はCASCADEするが、**確定済み調理記録は保持**する。家族条件変更後の古い提案は食事提案側で409・再確認の対象とする（§7-5・7-6）。

### 5-2. 苦手タグ・自由入力

`dislikes[]`は`kind`・`name`・`tag_code`・`group_code`を持つ。`kind`は`ingredient`／`flavor`、`name`は1〜20文字・空白のみ不可。`tag_code`／`group_code`は省略時null、応答では両キーを返す。コード形式は小文字英字で始まる英小文字・数字・アンダースコアの1〜30文字で、空白・改行を含む値は422。コードはマスター識別子であり、表示名や小分類とは別。

| 入力 | サーバー側の処理・エラー |
| --- | --- |
| 候補選択（`tag_code`あり） | food_tagsの存在・kindを検証。不明／種類不一致は422。**正式なname・group_codeはサーバーがマスターから取得**し、クライアントの送信値で上書きしない |
| 食材の自由入力（`kind: ingredient`・`tag_code: null`） | nameを保存。グループ内追加なら有効なgroup_codeを指定、グループ外はnull。不明group_codeは422 |
| 味付け（`kind: flavor`） | tag_code必須。自由入力は不可。group_codeに非nullがあれば422（候補選択時も拒否） |
| 同一メンバー内の重複 | kindと正規化後nameが同じものは統合。候補選択と自由入力が重なればタグ付きの候補を残す |

マスター検証エラーは422 `VALIDATION_ERROR`、例：`details[].field: "members[1].dislikes[0].tag_code"`。候補選択でも入力形式・nameの長さ等のスキーマ検証は省略しない。AIが出した候補だけで本人の選択・保存済みと扱わない。

**自由入力の登録と照合**：食材の自由入力の登録・保存は上記の契約を維持する。食事提案時の自由入力照合は未対応で、対応を見送っている。自由入力を保存できることと、食事提案でその内容を照合できることは別である。生成時の既知の制約・エラーと発表時の運用方針は§7-2、今後の検討範囲は§11-1を参照する。

**GET `/v1/food-tags`（候補取得）**：Firebase認証必須・家庭初期化／家族設定完了は不要。food_tags／food_tag_groupsをDBから読み取り、家庭固有情報を返さない。コード・候補件数は固定しない。

```json
{
  "ingredient_groups": [
    {"group_code": "vegetables", "name": "食材グループ（説明用）", "tags": [{"code": "example_food", "name": "食材候補（説明用）"}]}
  ],
  "ungrouped_ingredients": [],
  "flavors": [{"code": "example_flavor", "name": "味付け候補（説明用）"}]
}
```

例の候補コードは構造の説明用であり、実際に登録するコードは取得結果を使う。ルートの3項目はすべてarray・必須・null不可。`ingredient_groups[]`の`group_code: string`・`name: string`・`tags: array`、各候補の`code: string`・`name: string`も必須・null不可。グループと候補はそれぞれ`sort_order`・同順位`code`昇順。候補0件のグループも`tags: []`で返す。グループ非所属の食材は`ungrouped_ingredients`、味付けは`flavors`に返し、`kind=other`は苦手候補から除外する。全0件も3配列を空で返す。401／503・500は共通形式とし、家庭初期化前だけを理由に404としない。候補の自動追加・保存は行わない。

DB設計§4-4も統合`dislikes`に対応する。1人50件・家庭10人・タグのkind照合はAPIで検証し、DBは参照・一意・CHECK制約を担う。レシピの苦手判定に用いるタグコード一致と代替の条件は§7-2に従う。グループ・自由入力の照合範囲は、登録契約と区別して§11で管理する。

## 6. 写真AI読み取りAPI

### 6-1. POST `/v1/stocks/scan`

リクエスト：`multipart/form-data`、`front_image` と任意の `back_image`。1回1商品・写真最大2枚。読み取った候補は**保存せず、利用者が確認・修正後に** `POST /v1/stocks` を使う。

**判定できた項目と不明項目が混在する例**：

```json
{
  "status": "needs_review",
  "candidate": {
    "name": "ツナ缶（油漬）",
    "category_major_code": "fish",
    "category_major_custom": null,
    "category_minor_code": "canned_fish_in_oil",
    "quantity_type": "count",
    "quantity": null,
    "unit_code": "can",
    "expires_on": null,
    "expiry_precision": null,
    "expiry_type": null
  },
  "review_fields": ["quantity", "expires_on", "expiry_type"],
  "message": "数量と賞味期限を確認してください"
}
```

写真候補の `expiry_type` は、現行契約では **`best_before`／`use_by`／null** を返す。期限種類が読み取れない場合はnullとし、`review_fields` に追加する。`candidate` は登録用Stockと違い、値が不明ならnullにできる。§3の`estimated`対応を理由に写真AIへ目安日の自動計算・付与を追加しない。利用者が目安日を入力・確認して保存する契約は§3-2とし、写真候補自体へ`estimated`を追加する条件は未確定。

**判定不能（正常応答）例**：

```json
{
  "status": "unreadable",
  "candidate": null,
  "review_fields": [],
  "message": "読み取れませんでした。手入力してください"
}
```

- 読み取り候補のスキーマでは**null／不明値を許容**。登録APIの必須項目スキーマとは分離する。
- 「賞味期限」「消費期限」と製造日を取り違えないよう優先確認し、曖昧なら期限はnull＋確認対象にする。AIが不明値を勝手に埋めて確定させない。
- 判定不能は正常な `unreadable`、外部AI障害は502/503等に分ける。手入力へ遷移しても**既知の候補値を保持するのはフロント責務**とする。
- MVPではフロントエンドで送信前に画像を縮小せず、API側で入力を検証する。容量超過はHTTP 413、非対応形式はHTTP 415、破損画像はHTTP 422とする。これらは正常な`unreadable`や外部AI障害とは区別し、利用回数には算入しない（§6-2・§10）。
- 受理する画像形式の詳細、画像ごとの容量上限、リクエスト全体の容量上限、個別エラーコード・応答の詳細は確認事項として残す。画像の一時保持・削除・ログ保護はセキュリティ設計に従う。

### 6-2. 写真読み取り回数・同時実行枠

**適用する利用枠**：通常プランは無料・月5回、ライト・月30回、ファミリー・月100回。§8-2のお試し期間は**日30回**とし、試用中の写真利用を通常の月間利用枠へ算入しない。月間枠は日本時間（Asia/Tokyo）の毎月1日、試用日間枠は日本時間の午前0時にリセットする。月途中の契約開始でも日割り計算しない。上限値・プラン変更時の扱いは§8を参照する。

| 利用・結果 | 試用の日間枠 | 通常の月間枠 |
| --- | --- | --- |
| お試し期間中、入力候補が正常に返る | 1回 | 算入しない |
| お試し期間外、入力候補が正常に返る（ファミリーを含む） | 対象外 | 1回 |
| `unreadable`・AIエラー等で入力候補が返らない | 消費しない | 消費しない |
| 期限切れの予約 | 消費しない | 消費しない |
| 画像入力の413／415／422 | 消費しない | 消費しない |

`needs_review`のように一部が要確認でも、正常な入力候補が返れば対象の利用枠で1回とする。表裏2枚をまとめて送っても1回。全必須項目の読取成功や、後続の在庫保存完了を条件にしない。ただし、候補を得ても予約が期限切れなら正常確定せず、以下の409を返す。

**家庭単位の予約・確定**：画像の入力検証後・AI呼出し直前に予約する。認証から特定した家庭の行をロックし、適用される利用枠（日間／月間）の確認と予約を競合しないように行う。`completed`は確定分、`reserved`は処理中の枠を表す。予約の有効期間は作成から**5分**とし、有効な予約だけを枠の判定に含める。予約自体は利用回数の確定とは数えない。予約時刻は家庭ロック取得後に決定し、ロック待ちをまたぐJST日付・月の切替に対応する。AI待機中はDB接続・家庭ロックを保持しない。

1. 適用される枠の確定分だけで上限に達していれば、**429 `PHOTO_LIMIT_EXCEEDED`** を返す。
2. 確定分は上限未満でも、同じ利用枠の確定分と有効な予約で埋まっていれば、**429 `PHOTO_SLOT_BUSY`** を返す。
3. 空きがあれば`reserved`を確保してコミットし、家庭のロックを外してからAI読み取りを実行する。
4. 入力候補が正常に返る場合も、**確定時に予約の有効期限と`reserved`であることを確認**する。有効な予約だけを一度だけ`completed`へ変更し、`completed_at`を記録する。
5. 期限切れなら`completed`にしない。利用回数を消費せず、**409 `PHOTO_RESERVATION_EXPIRED`**と「読み取りの有効期限が切れました。もう一度お試しください」を返す。期限切れの枠は空き枠を占有し続けない。
6. `unreadable`・AIエラーは予約を解放し、利用回数を消費しない。再試行時は改めて空き枠を確認し、**新しい予約**を取得する。期限切れの古い予約を復活させない。

409・429は§10の共通エラー形式を使う。予約期限切れの409と、新規予約時の上限到達・枠不足の429を区別する。上限に達しても手入力登録は利用できる。

**予約期限切れのエラー例（HTTP 409）**：

```json
{
  "error": {
    "code": "PHOTO_RESERVATION_EXPIRED",
    "message": "読み取りの有効期限が切れました。もう一度お試しください",
    "details": []
  }
}
```

**DBとの対応**：DB設計§4-2b・4-10dに従い、通常月間枠と試用日間枠を分ける。

| DB項目・方針 | 通常の月間集計との対応 | お試しの日間集計との対応 |
| --- | --- | --- |
| `status` | `completed`が確定回数。処理中の枠は有効な`reserved`を別に数える | 日間枠でも確定分と有効な予約を分けて扱う |
| `is_counted` | `true`が対象。試用期間外はファミリーを含めて`true` | 試用中だけ`false`。家庭・当日・`false`・`completed`で確定回数を数える |
| `scanned_at` | 読み取り開始＝予約日時の日本時間の月に帰属する | 同じ日時の日本時間の日に帰属する。`completed_at`の日では数えない |
| `completed_at` | 一度だけ確定した日時を記録する。月間の帰属基準にはしない | 確定日時の記録として用い、試用日間の帰属基準にはしない |

枠の確認は、認証済み家庭と上記の集計期間・`is_counted`条件をそろえ、確定数に同じ区分の有効な予約数を加えて行う。試用中もファミリーも事前に枠を取り、AIを呼ぶ前に家庭のロックを外す。上限は通常月間が`plans.monthly_photo_limit`、試用日間が`app_settings.trial_daily_photo_limit`（30）、試用期間が`app_settings.trial_days`（DB設計v1.4・初期値14）、予約有効期間が`app_settings.photo_reservation_minutes`（5）を参照する。

確定時は家庭・予約ID・`reserved`・有効期限内の条件を満たす行だけを更新し、重複消費を防ぐ。DB設計§4-2bのとおり、期限切れ・予約行の削除により確定できない場合は409 `PHOTO_RESERVATION_EXPIRED`とし、新しい予約から再試行する。5分経過した予約は枠の集計にも確定にも使わない。

確定に失敗した候補を成功応答として返さない。検証済み候補が返せる場合だけ確定し、候補なし・AI障害・不正回答・処理キャンセルでは確保済み予約を解放する。解放失敗時も予約期限を過ぎれば枠を占有しない。

**接続確認が残る部分**：試用終了やプラン変更をまたぐ処理中予約、429で返す再試行情報、AIの具体的なタイムアウト値は関係者と確認する。確定済み／不存在予約の共通completeは409として扱い、成功応答のHTTP再送保証と混同しない。日間・月間の日時基準や算入フラグまで未確定とは扱わない。

## 7. 献立提案・レシピAPI

### 7-1. 公開APIとAI連携の責務分担

- 公開APIは認証済み家庭の在庫・家族条件を扱い、AIが選んだ結果を**検証して画面向けレスポンス**として返す。
- AIが返したレシピID、代替、人数、使用量、水量を無検証で公開しない。取得済みの登録レシピと一致させ、在庫割当量と不足量を分けてコード計算する。不足自体を理由に候補を一律除外しない（§7-2）。
- **Mastra AI AgentとDBレシピ検索Tool**を使用する。食事提案モデルはGemma 4 26B A4B、検索Toolでレシピを取得してから指定JSONへ整える2段階方式を採用し、予備モデルはgpt-oss-120b。ToolはDBに登録されたレシピから検索する。レシピID・在庫・水量の正当性はプログラムで検証する。Workflowは追加せず、Agentの2段階処理を用いる。正式なレシピマスターを検索し、実験用固定データを本番候補にしない。seedのcodeとDB数値IDを混同しない。
- 内部レシピ検索キャッシュの対象・キー・無効化・障害時の扱いは§7-8に従う。
- 内部HTTP・認証・配置は§7-8に従う。公開APIは内部の提案選択結果へ計算・検証・保存・利用枠制御を適用して応答を構成し、内部JSONをそのまま画面へ返さない。
- 実験用スキーマと公開APIスキーマは区別する。3日分の全食成立・部分達成・候補なし（0〜9食）を表せるようにし、実験用の9食固定スキーマで拒否しない。

### 7-2. AI出力の検証条件

公開APIのレスポンスにする前に少なくとも以下をコードで確認する。

1. レシピ検索Toolが**正常終了**したこと。
2. 選ばれたメイン・代替レシピIDが**そのリクエストで実際に取得したレシピ集合**に含まれること。
3. AIのJSONが期待スキーマに合致すること（ID、人数、メンバー割当、献立枠など）。
4. 対象者の苦手条件、代替の人数・使用量、家族全体の必要量・不足量を検証すること（通常の食事では大人1.0、3歳〜小学6年生0.8、0〜2歳0.0とし、乳幼児に通常の料理・代替料理を割り当てない）。
5. 調理モード・設備条件を満たすこと。被災時の「火なし」に電子レンジ調理を含めない。レシピの `cooking_method` は `非加熱`／`湯せん`／`湯沸かし・茹でる・煮る`／`炒める`／`電子レンジ` の5種類とする（DB設計v1.4）（`非加熱` は水戻しも含む）。
6. 家庭の`cooking_time_minutes`がnullでない場合、DB検索で主候補と直接代替の双方に`recipes.cook_minutes <= cooking_time_minutes`を適用する。上限ちょうどは含め、nullの場合は時間で絞らない。保存前の検証だけでなく検索候補そのものを絞り、上限超過のレシピを提案結果に残さない。
7. 登録済みのレシピ材料と在庫の対応、包装換算、累積使用量、在庫不足、水量がコード計算で確認されること。**材料と在庫は小分類が一致した場合のみ照合**する。小分類が`null`・未判定の場合は、大分類だけで自動照合しない。照合できない在庫は材料として採用せず、分類の確認が必要な状態として扱う。レシピ側の在庫使用材料（`recipe_ingredients.from_stock = true`）には小分類を設定する（DB設計v1.4 §4-12）。分類が一致しても、期限・量・単位等の他の検証を省略しない。
8. 名称・材料・手順は**AIが自由生成した文ではなく、登録済みレシピのデータから**返すこと。レシピ名はマスター更新で変わり得る表示値であり、参照にはrecipe_idを使用する。料理名からIDや商品分類を推測しない。
9. **賞味期限・消費期限とも期限切れの在庫を提案候補から除外する**。期限当日は除外しない。期限が近い有効な在庫を優先する。
10. レシピのタグ・代替レシピ・`can_be_main_meal`（true/false）・`cooking_method` を参照し、デザートだけを主メニューとして採用しない。

**Agentの選択・説明**：登録レシピ・対象者の苦手条件・代替関係を照合する。必要な代替料理を提供できない主料理は候補から除外し、別の適切な料理を選ぶ。適切な候補がなければ今日のごはんは候補なし、3日分は成立した食事枠のみの部分成立または候補なしとする。代替が不要な場合は`alternatives: []`。レシピ材料と家庭の在庫を同一視せず、実際に使わない食材を使用すると説明しない。必要量・不足量はBackendの計算を正とし、自由文の意味的な正しさをJSONスキーマ検証だけで保証しない。

**苦手タグ・代替の共通条件**：通常食対象者は`infant`を除く人数係数が正の家族。本人の苦手`tag_code`と主料理の`tags[].code`が一致する場合、その本人に代替が必要となる。登録された主料理・代替料理の組に加え、本人の苦手タグ・主料理のタグ・`recipe_alternatives.dislike_tag_code`の3つが一致し、代替料理に本人のいずれの苦手タグも含まれず、設備・調理水・調理時間の条件を満たすことを必要とする。代替関係のタグがnull／不一致の場合は利用できない。該当者全員への代替を提供できない主料理、または主料理を食べる通常食対象者が残らない候補は選ばない。代替関係が存在するだけでは代替を選ばず、苦手条件のない家族や乳幼児を代替対象者に含めない。

**対象者のPython導出**：Agentは主料理・代替料理のIDと理由を選択し、Stage1・Stage2の出力に`member_refs`・人数・対象者を含めない。Backendは原出力の一致・厳密なスキーマ・実取得ID・直接代替関係を検証し、保存トランザクション内で家庭条件を再確認した後、上記の共通条件により苦手な本人だけを確定する。対象者を付けた内部選択結果は原出力と分離し、既存の対象者安全検証・人数換算へ渡す。乳幼児や苦手条件のない家族を対象へ追加しない。

同一候補・同一食内の同じ代替IDの繰り返しは同一料理の選択を意味し、人数・数量を増やす指定ではない。**原出力の検証後にPythonで対象者を集約し、新規提案の同一代替料理は1行へまとめる**。その行の`member_ids`・人数係数・年齢区分別人数・材料量・調理水は、対象者全員に基づく。必要量を計算した後の包装数は、従来どおり同一食・同一在庫で合算後に切り上げる。公開JSONの構造は維持するが、分割時に比べ代替の表示行数は減り、各行の人数・量は集約値となる。旧保存提案の分割行・数量・NULL snapshotは再計算・集約しない。

複数種類の代替IDを同一食へ選ぶ汎用的な対象者割当は未対応。選ばれた場合は固定内部診断`MULTIPLE_ALTERNATIVE_RECIPES_UNSUPPORTED`で拒否し、公開は既存の502 `AI_OUTPUT_INVALID`とする。ID順・配列順で振り分けたり、一部の代替を削除して正常な部分成立へ変換したりしない。適切な別の主料理の選択と正常な候補なし・部分成立の区別は維持する。今後の複数種類への割当規則は§11-1で管理する。

**対象者のコード検証**：Backendの家庭別検索候補の絞り込みと採用時の検証で上記の条件を共通に使う。家庭条件の判定はキャッシュされたレシピマスター取得後に行い、他家庭や変更前の家族条件を流用しない。対象者の重複・過剰、乳幼児への通常食割当、必要な代替の欠落、代替関係タグの不一致、主料理の対象者不在などは不正出力として拒否する。除外した料理や不正な代替を含むAI出力を、黙って削除して候補なし・部分成立に変換しない。Stage2は原回答の整形のみを行い、内容を補正しない。自由入力・グループの照合範囲および全員乳幼児の場合の方針は§11に従い、本条件から独自に確定しない。

Mastraのモデル向け検索結果では、苦手タグを照合できる通常食対象者がいる場合、その主料理に苦手が一致する人がいなければ代替関係をAgentへ渡さない。代替料理も他の主候補や必要な代替でなければモデル向け結果から除く。主候補・Backendの取得済み台帳は変更しない。自由入力の苦手や通常食対象者がいない場合の既存の未確定扱いは変えない。

**期限種類の計算方針（未解決）**：在庫CRUDは、日付・精度がある`expiry_type=null`と、期限日・精度を指定した`expiry_type="estimated"`の登録・保存を許可する（§3-1）。ただし、これらの在庫が提案対象料理の材料計算に使われる場合、現行の`_amount`は期限種類NULLに`EXPIRY_ELIGIBILITY_PENDING`、`estimated`に`ESTIMATED_EXPIRY_POLICY_PENDING`を返す。原因を区別する内部理由は異なるが、どちらも計算結果を採用せず、固定診断`stage=calculation`・`internal_code=CALCULATION_POLICY_PENDING`となり、公開APIはHTTP 502 `AI_OUTPUT_INVALID`を返す。内部の`internal_code`・理由コードは公開`error.code`として返さない。通常の量不明案内・正常な候補なし／部分成立とは区別し、提案の保存・利用回数確定を行わず予約を解放し、以前の提案を保持する。公開コードだけでAIの選択やJSON形式が原因と断定しない。

期限種類NULL・`estimated`の在庫を計算へ採用・除外する条件や案内は§11の確認事項であり、賞味期限へ自動補完せず、在庫APIの入力不正422にも読み替えない。期限なし在庫を編集する画面の初期値は、既存の日付あり・種類NULLまたは`estimated`のデータや計算処理を変更するものではなく、この502の解消を意味しない。

**既知の制約（対応見送り）**：以下は現行の制約として残っており、不具合が解消したものではない。

- **自由入力の苦手食材**：`tag_code: null`の自由入力とレシピの照合は未対応。通常食対象者の苦手条件に自由入力が含まれ、非空の提案の対象者を検証する場合などに、今日のごはん・3日分とも`502 AI_OUTPUT_INVALID`となる。自由入力の登録・保存仕様（§5-2）は維持し、照合できたとみなしたり、正常な候補なしへ読み替えたりしない。
- **牛乳・豆乳の在庫割当**：両者は同一小分類`long_life_milk_and_soy_milk`に属する。現行の在庫割当は小分類・期限・単位等で行い、商品名や原材料まで照合しないため、豆乳を使う料理に牛乳在庫が割り当てられるなど、意図しない代用割当が発生し得る。苦手タグに基づく代替料理の選択と、使用在庫の商品単位の適合は別の判定である。小分類の分割・商品単位の照合は§11-1の今後の検討事項とする。
- **種類・味付けの異なるアルファ米の在庫割当**：白飯・五目・わかめ等は同一小分類`alpha_rice`に属する。小分類・期限・単位等での割当では、料理が想定する種類と異なるアルファ米へ意図せず代用されることがある。通常のレシピ選択・苦手タグ判定と、実商品の種類・味付けの適合を区別する。今回は対応を見送り、商品単位の照合・小分類変更は今後の検討事項とする。

**発表時の運用上の回避策（APIの動作仕様とは別）**：自由入力の苦手食材は使用せず、牛乳・豆乳や種類・味付けの異なるアルファ米については、意図しない代用割当が起こる在庫・レシピ・苦手条件の組み合わせを避ける。この運用方針は入力の受付条件や在庫の自動割当処理を変更せず、上記の制約を解消するものではない。

**状態の意味を分離する**：

| 状態・原因 | 意味 |
| --- | --- |
| `success` | 検証済みの提案が成立 |
| `partial` | 有効な一部だけ成立（例：9食のうち7食） |
| `not_found` | 検索は正常で条件を満たす候補がない |
| `validation_failed` | AIのJSONスキーマ・実取得レシピID・対象者割当などが不正 |
| `calculation_unknown` | 正常登録された在庫でも包装容量・大袋の量などが不足し、計算不能 |
| `insufficient_stock` | 計算はできるが在庫量が不足 |
| `service_unavailable` | 検索Toolや外部AIとの通信障害 |

`calculation_unknown`・`insufficient_stock`は**計算状態／理由の分類**であり、公開APIのルートstatusやHTTPエラーへそのまま置き換えない。

**不足・量不明の採用**：在庫不足でも追加で必要な材料を明示して候補に残す。量不明は「量の確認が必要」と案内し、計算済み0と区別する。調理確定では保存した既知の割当分だけを減算し、量不明の数管理在庫は自動減算せず調理後の手動更新を案内する。大袋は在庫IDを紐付け、個数・g等を推測せず、利用者が調理後の残量を選ぶ（§7-6）。未合意の包装換算・不正なAI応答まで正常候補として許可する意味ではない。

**調理時間の定義**：`cooking_minutes`は手を動かす調理時間で、戻す・冷ますなどの待ち時間を含めない。商品ごとに異なる待ち時間は手順・注意書きで案内する。家庭の上限（10／20／30分）はこの値に対して適用する。

**不足案内の表示**：利用者向けの不足材料・買い足し案内では、食事区分コード`breakfast`／`lunch`／`dinner`を朝食／昼食／夕食、単位コードを正式な単位マスターの表示名（例：`bag`→袋、`can`→缶）に変換する。数量と単位の間に空白を入れず、小数の不要な末尾0を除く。個数管理単位`can`・`bag`・`piece`・`bottle`・`pack`・`box`・`meal`は表示時に整数へ切り上げ、計量単位`g`・`ml`は切り上げず末尾0だけを除く。量不明時の新規提案では「量を確認し、調理後に残量を更新してください」と案内する。旧snapshotの保存済み案内は書き換えない。この表示変換は不足案内に限り、レシピ本来の分量、内部の必要量・不足量、在庫割当・保存数値・在庫減算を変更しない。コード・JSONの型と構造はそのまま。

**量確認案内の集約**：新規提案では、同一候補／同一食内で材料名・小分類・単位・確認理由が一致する量確認案内を1件にまとめる。在庫に起因する理由は確認対象の在庫IDも一致する場合に限る。`PRIOR_ALLOCATION_UNKNOWN`は元の原因を追跡でき、同じ根本原因に付随すると確認できる場合だけ同一として扱う。原因・照合情報が不明な場合はまとめない。別材料・別単位・別食・異なる確認理由の案内、既知の不足量、料理別の必要材料量は維持する。この集約は表示用であり、在庫割当・保存使用量・version・調理確定時の減算を変えない。

**人数・分量・水量**：

- 登録材料量・調理水量はいずれも**`recipes.servings`人分**。対象者の係数合計をT、登録人数をS、登録量をAとし、**`A × T ÷ S`**で換算する。先に掛け、途中で2桁へ丸めない。材料量不明はnullを維持する。登録人数は正数を検証する。
- 調理水はDB整数mlをDecimalにして同じ式を再利用する。0ml・対象人数0なら0。不正な負数・型を拒否する。**各料理・1食の人数換算では丸めず、対象の主／代替を合計した後に1ml単位で切り上げる**。3日分全体の`water.cooking_required_ml`と保存する計画合計に適用し、各食の`cooking_water_ml`・snapshotは合計前のnumberを保持する。今日の候補間は合算しない。
- 内部精度28桁・ROUND_HALF_EVENは**暫定**。換算関数はローカルcontextを利用し、基礎計算を連ねる呼出元も全体の精度を維持する。グローバル設定を変更しない。循環小数は暫定精度の範囲となる。調理水合計の1ml切り上げ・缶／本／パック／個／袋／食の物理消費と、それ以外の未確定の最終丸めを区別する。
- レシピと在庫は小分類一致のみ。1材料以上の一致で**検索候補**にできるが、全材料が足りる保証ではない。主候補は`can_be_main_meal=true`、火なしは火・電子レンジとも不使用、調理水なしは`uses_cooking_water=false`。DB検索順はID順の安定列挙であり、期限等の提案順位ではない。
- 直接の代替レシピ・タグ（`group_code`含む）・`note`も取得する。取得できた代替が設備・家族・分量条件を満たすかは採用前に検証し、検索取得だけで適合扱いにしない。
- **調味料の前提**：調味料は在庫管理の対象にせず、さしすせそ（砂糖・塩・酢・しょうゆ・みそ）＋油＋マヨネーズ・ケチャップは家にある前提とする。使う調味料は登録レシピの材料として詳細画面で確認できるようにする。現行データの`from_stock=false`はこの調味料で、不足量計算・在庫割当から外す。名前・不明な量／単位は保持し、0や架空の分量で埋めない。調味料以外への拡張は事前相談する。在庫POSTに名称だけで拒否する新たな422条件を追加する趣旨ではない。
- **在庫割当**：小分類・期限・単位・内容量を検証し、期限順に割り当てる。今日の候補ごとに独立して計算し、3日分は日・朝昼晩順で先の使用分を引く。
- **数管理の缶・本・パック・個・袋・食（`can`・`bottle`・`pack`・`piece`・`bag`・`meal`）**：人数換算後の必要材料量は変えず、1食内・同一在庫の使用量を合算して物理的な使用個数を整数に切り上げる。開封残量は次の食事に持ち越さない。今日の候補ごとに独立計算し、3日分は食ごとの整数使用量で累積割当する。提案・詳細APIと「作った」は保存した同じ整数使用量を使い、確定時に別計算しない。火なしでは使い切りを優先し、端数候補を一律に除外せず、開封後の注意書き・noteを保持する。大袋の個数換算は行わずIDを紐づけて手動残量更新とする。箱・大袋・離乳食の扱いはこの整数消費の拡張で変更しない。その他の包装換算・材料量の最終丸めは§11の確認事項。

### 7-3. POST `/v1/meal-suggestions`（今日のごはん）

UI-008の画面接続仕様。Firebase認証・家庭初期化を必須とし、認証UIDから家庭・家族条件・在庫を取得する。入力から家庭の所有権を決めない。家族1人以上かつ調理時間ありという家族設定条件を満たさなければ409 `FAMILY_NOT_CONFIGURED`。全員乳幼児時の提案・専用食の扱いは通常食係数0と区別して§11の確認事項。

**リクエスト**

```json
{
  "max_results": 3
}
```

| 項目 | 型 | 必須・省略・null | 制約 |
| --- | --- | --- | --- |
| `max_results` | integer | 任意、省略時3、null不可 | 1〜3。真偽値・文字列・小数・範囲外は422 |

最大3候補。期限1か月以内の有効な在庫を優先し、なければ他の有効な在庫から期限が近い順に選ぶ。検索Toolの取得件数と、画面へ返す候補数を区別する。

今日のごはんのmodeは`normal`。任意の家庭ID・家族・在庫・モードを本文から受け付けず、未知キーは422。

生成POSTは「レシピを探す」等の明示操作だけで実行する。初回表示・再読み込み・候補切替では送信せず、生成中の二重実行を防ぐ。通信／生成失敗時は表示済み候補と選択位置を保持する。主候補の詳細にはその候補の`recipe_id`と`suggestion_id`を渡し、代替レシピのマスター詳細には代替の`recipe_id`だけを渡す。主料理のsuggestion_idを代替へ流用しない。

**成功時（200）**

```json
{
  "status": "success",
  "suggestions": [
    {
      "suggestion_id": "601",
      "recipe_id": "901",
      "recipe_name": "料理A",
      "servings": 1.8,
      "cooking_minutes": 15,
      "reason": "期限が近い在庫を使えるため",
      "nutrition_groups": [
        "staple",
        "protein",
        "vegetable"
      ],
      "no_fire": false,
      "no_cooking_water": true,
      "stock_uses": [
        {
          "stock_id": "101",
          "stock_version": 1,
          "stock_name": "ツナ缶",
          "expires_on": "2027-07-31",
          "expiry_precision": "month",
          "quantity": 2,
          "unit_code": "can",
          "calculation_status": "verified"
        }
      ],
      "additional_ingredients": [],
      "alternatives": [],
      "age_group_counts": {
        "adult": 1,
        "elementary": 1,
        "preschool": 0
      }
    }
  ],
  "member_count": 2,
  "message": "今日のごはんの候補です",
  "water": {
    "reference_period_days": 3,
    "reference_required_ml": 18000,
    "stock_available_ml": 12000,
    "stock_known_ml": 12000,
    "shortage_ml": 6000,
    "calculation_status": "verified",
    "message": "水があと6L必要です"
  }
}
```

| 項目 | 型 | 必須・null | 意味 |
| --- | --- | --- | --- |
| `status` | string | 必須・不可 | `success`／`not_found` |
| `suggestions` | array | 必須・不可 | successは1〜max_results件、not_foundは[] |
| `member_count` | integer | 必須・不可 | 乳幼児を含む家族の実人数。料理ごとの人数内訳とは区別する |
| `water` | object | 必須・不可 | 候補なしでも返す3日分の備え。型は§7-4「水の返却項目」 |
| `message` | string | 必須・null不可 | 候補なし等の利用者向け案内 |

**候補の項目**（`suggestions[]`）

| 項目 | 型 | 必須・null | 意味 |
| --- | --- | --- | --- |
| `suggestion_id`／`recipe_id` | string | 必須・不可 | 1候補の保存ID／登録レシピID。数字文字列 |
| `recipe_name` | string | 必須・不可 | 登録済みのレシピ名 |
| `servings` | number | 必須・不可 | 主料理の対象人数係数合計。代替対象者分を重複計上しない |
| `age_group_counts` | object | 必須・不可 | その主料理の年齢区分別実人数。定義は下記 |
| `cooking_minutes` | integer | 必須・不可 | 登録レシピの手を動かす調理時間（分、0以上）。待ち時間を含めない |
| `reason` | string | 必須・不可 | 短い提案理由 |
| `nutrition_groups` | array of string | 必須・不可 | `staple`／`protein`／`vegetable`。該当なしは[] |
| `no_fire`／`no_cooking_water` | boolean | 必須・不可 | 火・電子レンジとも不要／調理水不要のマーク |
| `stock_uses` | array | 必須・不可 | その1候補の在庫割当。要素の型は下表 |
| `additional_ingredients` | array | 必須・不可 | 追加食材。なしは[]。要素は`name: string`と`quantity_text: string または null`（ともにキー必須）。量不明を補完しない。同一候補内の量確認案内の集約条件は§7-2 |
| `alternatives` | array | 必須・不可 | 個人別代替。なしは[]。要素の型は下表 |

**年齢区分別人数**：`age_group_counts`は`adult`（大人）、`elementary`（小学生）、`preschool`（未就学児）の3キーを必須とし、各値は0以上のinteger・null不可。今日のごはん・3日分とも、Backendが提案時の家族年齢区分と検証済み対象者IDから集計する。`servings`から逆算せず、主料理には代替対象者を含めない。0〜2歳は3キーの人数に含めないが、ルートの`member_count`と備蓄水の実人数には含める。

**使用在庫**（生成時の `stock_uses[]`）

| 項目 | 型 | 必須・null | 意味 |
| --- | --- | --- | --- |
| `stock_id` | string | 必須・不可 | 同じ家庭の在庫ID |
| `stock_version` | integer | 必須・不可 | 提案時の版、1以上 |
| `stock_name` | string | 必須・不可 | 提案時の商品名 |
| `expires_on` | string（date）またはnull | 必須・可 | YYYY-MM-DD。採用可能な在庫条件は§7-2・§11 |
| `expiry_precision` | string またはnull | 必須・可 | day／month。期限表示に使用 |
| `quantity` | integer またはnull | 必須・可 | 物理的な使用個数。使用分の既知量は正の整数、不明はnull |
| `unit_code` | string またはnull | 必須・可 | DBの単位コード。推測しない |
| `calculation_status` | string | 必須・不可 | verified／unknown。unknownのquantityはnull |

量不明を含む候補は§7-2の案内と手動更新を前提に扱う。nullを0へ置換せず、既知の整数消費量と混ぜない。保存済み在庫が削除されてstock_idのFKがnullになった場合の詳細表示・確定可否は§7-5で区別する。

**個人別代替**（`alternatives[]`の要素例）

```json
{
  "member_ids": [
    "402"
  ],
  "display_reason": "カレーが苦手な人はこちら",
  "recipe_id": "902",
  "recipe_name": "料理B",
  "servings": 0.8,
  "age_group_counts": {
    "adult": 0,
    "elementary": 1,
    "preschool": 0
  }
}
```

`member_ids: array of string`（空不可・家庭内メンバーID）、`display_reason: string`、`recipe_id: string`、`recipe_name: string`、`servings: number`、`age_group_counts: object`はすべて必須・null不可。年齢区分別人数は主料理と同じ3キーで、その代替の対象者だけを集計する。呼び名を表示せず、苦手な本人だけを対象にする。主料理1.0人分＋代替0.8人分なら合計1.8人分であり、上の成功例の主料理1.8人分へさらに0.8人分を加える例ではない。

**候補なし（200）**

```json
{
  "status": "not_found",
  "suggestions": [],
  "member_count": 2,
  "water": {
    "reference_period_days": 3,
    "reference_required_ml": 18000,
    "stock_available_ml": null,
    "stock_known_ml": 6000,
    "shortage_ml": null,
    "calculation_status": "partial",
    "message": "ストックの水容量を確認してください"
  },
  "message": "条件に合うレシピが見つかりませんでした"
}
```

水容量不明を0や「不足なし」に変換しない。候補なしでも水の備えを表示する。各候補は独立した選択肢であり、複数候補の調理水を合算しない。取得済み候補内の切替はAI再実行・回数消費なし。新規生成の操作とは区別する。

### 7-4. POST `/v1/meal-plans`（3日×朝昼晩）

UI-009の画面接続仕様。認証・家庭・家族条件の取得は§7-3と同じ。

**リクエスト**

```json
{
  "mode": "no_fire",
  "days": 3
}
```

| 項目 | 型 | 必須・省略・null | 制約 |
| --- | --- | --- | --- |
| `mode` | string | 必須・null不可 | normal／no_fire／no_cooking_water |
| `days` | integer | 任意、省略時3、null不可 | 3のみ。1週間献立は追加しない |

文字列・真偽値をdaysの整数へ自動変換せず、制約違反は422。火なしには電子レンジを含めない。1モードずつ生成する。

生成POSTは「3日分のメニューを探す」等の明示操作だけで実行し、初回表示・再読み込み・モード選択だけでは送らない。生成中の二重実行を防ぐ。失敗時は前回の献立とその生成モードを保持し、選択中のモードと混同しない。各食の詳細へはその食の`recipe_id`と`suggestion_id`を渡し、代替には主料理のsuggestion_idを付けない。

このAPIは3日分のみを対象とし、1週間の献立生成や買い物リストの7日分計算とは別とする。

**部分達成（200）**

```json
{
  "status": "partial",
  "plan_id": "701",
  "mode": "no_fire",
  "requested_meals": 9,
  "planned_meals": 1,
  "member_count": 2,
  "meals": [
    {
      "day": 1,
      "meal": "breakfast",
      "suggestion_id": "602",
      "recipe_id": "901",
      "recipe_name": "料理A",
      "servings": 1.8,
      "age_group_counts": {
        "adult": 1,
        "elementary": 1,
        "preschool": 0
      },
      "alternatives": [],
      "nutrition_groups": ["staple", "protein"],
      "no_fire": true,
      "no_cooking_water": false,
      "cooking_water_ml": 250
    }
  ],
  "stock_usage_totals": [
    {
      "stock_id": "101",
      "stock_name": "ツナ缶",
      "expires_on": "2027-07-31",
      "quantity": 2,
      "unit_code": "can",
      "calculation_status": "verified"
    }
  ],
  "shortages": [],
  "water": {
    "reference_period_days": 3,
    "reference_required_ml": 18000,
    "stock_available_ml": null,
    "stock_known_ml": 6000,
    "shortage_ml": null,
    "cooking_required_ml": 250,
    "cooking_known_ml": 250,
    "calculation_status": "partial",
    "message": "ストックの水容量を確認してください"
  },
  "baby_stocks": null,
  "unfilled_slots": [
    {"day": 1, "meal": "lunch", "reason_code": "NO_SELECTION"},
    {"day": 1, "meal": "dinner", "reason_code": "NO_SELECTION"},
    {"day": 2, "meal": "breakfast", "reason_code": "NO_SELECTION"},
    {"day": 2, "meal": "lunch", "reason_code": "NO_SELECTION"},
    {"day": 2, "meal": "dinner", "reason_code": "NO_SELECTION"},
    {"day": 3, "meal": "breakfast", "reason_code": "NO_SELECTION"},
    {"day": 3, "meal": "lunch", "reason_code": "NO_SELECTION"},
    {"day": 3, "meal": "dinner", "reason_code": "NO_SELECTION"}
  ],
  "message": "1食まで組めました"
}
```

この例は実人数2人・食事係数1.8人分で、主料理の対象者は大人1人・小学生1人。年齢区分別人数の定義は§7-3と共通。水容量の一部不明はnullと確認案内で示し、既知量だけを計算する。量不明の扱いは§7-2・§7-6に従う。レシピ・在庫・人数・個数は説明用であり、正式レシピの換算実績ではない。

| 項目 | 型 | 必須・null | 意味 |
| --- | --- | --- | --- |
| `status` | string | 必須・不可 | success／partial／not_found |
| `plan_id` | string | 必須・不可 | 提案全体の保存ID |
| `mode` | string | 必須・不可 | 要求した3モードのいずれか |
| `requested_meals` | integer | 必須・不可 | 9固定 |
| `planned_meals` | integer | 必須・不可 | 成立した0〜9食 |
| `member_count` | integer | 必須・不可 | 乳幼児を含む家族の実人数。各料理の対象人数とは別 |
| `meals` | array | 必須・不可 | 成立食だけを日・朝昼晩順で返す。0食なら[] |
| `stock_usage_totals` | array | 必須・不可 | 成立食の累積在庫使用量。なしは[] |
| `shortages` | array | 必須・不可 | 不足情報。なしは[]。未成立理由や量不明がないという意味ではない |
| `water` | object | 必須・不可 | 下記の水量情報 |
| `baby_stocks` | array またはnull | 必須・可 | 下記の乳幼児向け在庫 |
| `unfilled_slots` | array | 必須・不可 | 未成立枠。全9食成立時は[] |
| `message` | string | 必須・null不可 | 成立食数等の案内 |

**各食**（`meals[]`、すべてキー必須・null不可。ただし調理水だけnull可）

| 項目 | 型・制約 |
| --- | --- |
| `day`／`meal` | integer 1〜3／string breakfast・lunch・dinner |
| `suggestion_id`／`recipe_id`／`recipe_name` | string。前2項目は数字文字列 |
| `servings` | number。主料理対象者の係数合計 |
| `age_group_counts` | object。主料理を食べる対象者の年齢区分別人数。型・必須キー・集計規則は§7-3と同じ |
| `alternatives` | §7-3と同じ基本要素のarray。なしは[]。各代替にもその対象者の`age_group_counts`を必須で返す |
| `nutrition_groups` | §7-3と同じarray of string |
| `no_fire`／`no_cooking_water` | boolean |
| `cooking_water_ml` | number またはnull。その食の主料理・代替を人数換算した調理水。合計前の丸めをしない |

3日分の代替も、例のように各料理の対象者について3つの人数を返す。`member_ids`・`servings`と人数内訳は同じ対象を指し、0〜2歳は通常の主料理・代替のいずれにも割り当てない。

```json
{
  "member_ids": ["402"],
  "display_reason": "料理が苦手な人はこちら",
  "recipe_id": "902",
  "recipe_name": "料理B",
  "servings": 0.8,
  "age_group_counts": {
    "adult": 0,
    "elementary": 1,
    "preschool": 0
  }
}
```

`stock_usage_totals[]`は`stock_id: string`、`stock_name: string`、`expires_on: date または null`、`quantity: integer または null`、`unit_code: string または null`、`calculation_status: string (verified／unknown)`を必須キーとして返す。期限違いの同名商品は在庫IDで区別する。**全体集計を1食の「作った」に使わず、その食のsuggestion_idで個別割当を取得する。**

**状態・枠の不変条件**

| status | 成立食数 | meals | unfilled_slots |
| --- | --- | --- | --- |
| success | 9 | 9食 | [] |
| partial | 1〜8 | 成立した食事 | 残り1〜8枠 |
| not_found | 0 | [] | 全9枠 |

`planned_meals === meals.length`、`unfilled_slots.length === 9-planned_meals`。成立枠・未成立枠を合わせて9枠、同じday／mealの重複禁止。各食の主／代替を含めた必要量を計算し、先の割当を引きながら累積在庫を検証する。正常な候補なし・部分達成は200とし、AI／DB障害や不正応答を0食へ偽装しない。

**3日分の候補なし（200）**

```json
{
  "status": "not_found",
  "plan_id": "701",
  "mode": "no_fire",
  "requested_meals": 9,
  "planned_meals": 0,
  "member_count": 2,
  "meals": [],
  "stock_usage_totals": [],
  "shortages": [],
  "water": {
    "reference_period_days": 3,
    "reference_required_ml": 18000,
    "stock_available_ml": null,
    "stock_known_ml": 6000,
    "shortage_ml": null,
    "cooking_required_ml": 0,
    "cooking_known_ml": 0,
    "calculation_status": "partial",
    "message": "ストックの水容量を確認してください"
  },
  "baby_stocks": null,
  "unfilled_slots": [
    {
      "day": 1,
      "meal": "breakfast",
      "reason_code": "NO_SELECTION"
    },
    {
      "day": 1,
      "meal": "lunch",
      "reason_code": "NO_SELECTION"
    },
    {
      "day": 1,
      "meal": "dinner",
      "reason_code": "NO_SELECTION"
    },
    {
      "day": 2,
      "meal": "breakfast",
      "reason_code": "NO_SELECTION"
    },
    {
      "day": 2,
      "meal": "lunch",
      "reason_code": "NO_SELECTION"
    },
    {
      "day": 2,
      "meal": "dinner",
      "reason_code": "NO_SELECTION"
    },
    {
      "day": 3,
      "meal": "breakfast",
      "reason_code": "NO_SELECTION"
    },
    {
      "day": 3,
      "meal": "lunch",
      "reason_code": "NO_SELECTION"
    },
    {
      "day": 3,
      "meal": "dinner",
      "reason_code": "NO_SELECTION"
    }
  ],
  "message": "条件に合うレシピが見つかりませんでした"
}
```

この0mlは成立食が0食であるための確認済みの調理水合計であり、容量不明の水在庫を0とした値ではない。

**未成立理由**

`unfilled_slots[]`の`day: integer`、`meal: string`、`reason_code: string`は必須・null不可。day／mealの範囲は上記と同じ。

| reason_code | 表示する意味 |
| --- | --- |
| INSUFFICIENT_STOCK | 在庫不足 |
| INSUFFICIENT_RECIPES | 条件に合うレシピ不足 |
| EQUIPMENT_CONDITION_VIOLATION | 調理条件に不適合 |
| CALCULATION_UNKNOWN | 必要量・在庫量等が計算不能 |
| NO_SELECTION | その食事枠に選択なし |

理由コード名は画面接続用API仕様。各理由の具体的な判定条件は確認待ち。根拠のある理由だけ返し、NO_SELECTIONから在庫不足を断定しない。未知のコードを受けた画面は汎用の案内を表示する。

**不足情報**

```json
{
  "kind": "stock",
  "stock_id": "101",
  "stock_name": "ツナ缶",
  "expires_on": "2027-07-31",
  "missing_quantity": 2,
  "unit_code": "can",
  "calculation_status": "verified",
  "message": "あと2缶必要です"
}
```

`shortages[]`は`kind: string (stock／ingredient／recipe)`、`stock_id: string または null`、`stock_name: string または null`、`expires_on: date または null`、`missing_quantity: number または null`、`unit_code: string または null`、`calculation_status: string (verified／unknown)`、`message: string`を必須キーとして返す。`message`は利用者向け表示で、単位名・数量書式は§7-2の規則に従う。画面はこの案内を表示し、`missing_quantity`の小数や単位コードを併記して矛盾した買い足し表示を作らない。`missing_quantity`は数値の不足量を保持し、表示文字列の切り上げを数値へ反映しない。対応する在庫がなければstock_idはnullとし、架空の在庫IDを作らない。missing_quantityは不足量であり総必要量ではない。計算不能はnull＋案内で区別する。同一食内の量確認案内は§7-2に従って集約し、別の食事の案内はまとめない。

不足は追加材料を案内して候補に残し、量不明はnull＋確認案内とする（§7-2）。正常な不足情報と形式不備を混同せず、shortages=[]だけで不足なしとは表示しない。1食snapshotの不足情報は材料単位であり、この計画全体のshortagesの型とは分ける（§7-5）。

**水の返却項目**（今日のごはんと共通）

| 項目 | 型 | 必須・null | 意味 |
| --- | --- | --- | --- |
| `reference_period_days` | integer | 両APIで必須・不可 | 3 |
| `reference_required_ml` | number | 両APIで必須・不可 | 実人数×3000ml×3日 |
| `stock_available_ml` | number またはnull | 両APIで必須・可 | 全量を確認できる水在庫。容量不明を含めばnull |
| `stock_known_ml` | number | 両APIで必須・不可 | 確認できた容量だけの合計 |
| `shortage_ml` | number またはnull | 両APIで必須・可 | 総量が確認できればmax(目安−在庫,0)、不明ならnull |
| `cooking_required_ml` | number またはnull | 3日分で必須・可、今日では返さない | 成立食の主／代替を合計後1ml単位で切り上げた調理水。計算不能ならnull |
| `cooking_known_ml` | number | 3日分で必須・不可、今日では返さない | 確認できた調理水を合計後1ml単位で切り上げた値 |
| `calculation_status` | string | 両APIで必須・不可 | verified／partial／unknown |
| `message` | string | 両APIで必須・不可 | 不足や確認が必要なことの案内 |

0は確認済みの量、nullは総量不明。既知分0でも総量0とは限らない。在庫が0件と確認できた空集合は0ml。verifiedは在庫総量・調理水など必要な計算対象がすべて判明、partialは一部不明だが確認できた対象もある、unknownは必要な総量が不明で対象の既知分も得られない状態とする。Backendが確認できた対象の有無で設定し、画面は既知分の数値が0というだけでpartial／unknownを推測しない。不明な総量は各nullで示す。候補件数のpartialとは別の計算状態であり、verifiedも「水が十分」を意味しない。

目安は乳幼児を含む実人数を使い、成立食数に応じて減らさない。調理水は内訳であり目安へ二重加算しない。容量不明の本数からmlを推測しない。洗浄・湯せんの水は別途必要と案内する。画面はml→Lの表示換算を行える。合計調理水の1ml切り上げはBackendが行い、画面で各食を先に丸め直さない（§7-2）。

**乳幼児向け在庫**

```json
[
  {
    "subcategory_code": "baby_food",
    "quantity": 3,
    "unit_code": "meal"
  },
  {
    "subcategory_code": "infant_formula",
    "quantity": 2,
    "unit_code": "bottle"
  }
]
```

各要素の`subcategory_code: string`、`quantity: integer または null`、`unit_code: string または null`は必須キー。単位・分類はDBマスターから返し、上の説明値を固定対応表にしない。乳幼児なしはbaby_stocks=null、乳幼児あり・対象在庫0件は[]。異なる単位を合算せず、量不明を0にしない。離乳食の食数換算・不足食数・ミルク必要量を独自計算しない。月齢別計算・離乳食レシピはWANT。

**画面状態と保存の境界**

生成のsuccess／partial／not_found、空配列、量不明のnull、HTTPエラーを別に判定する。正常な部分達成は成立食と未成立枠を保存し、1食でも成立すれば利用回数は1回確定する。候補なしは非算入（§7-7）。読込中・通信失敗はフロント側の状態。通信失敗時に以前の結果を成功した新規結果で上書きしない。9食未達でも未成立枠と理由を表示する。印刷はブラウザの印刷機能を使い、災害時は印刷・スクリーンショットで参照する。

#### 保存済み献立のGET

認証家庭・種類・モード別の保存済み献立を取得する公開契約を以下に定義する。snapshot v2・旧データ互換・AI再実行なしの取得を維持する。生成POSTのJSON・制約と調理後の戻り先は変更しない。画面接続・遷移、およびGETに含まれない情報の表示範囲・取得元は別の確認事項として§11に残す。

- 今日：`GET /v1/meal-suggestions`。queryなし。
- 3日分：`GET /v1/meal-plans?mode=normal`。`mode: string`は省略時normal、normal／no_fire／no_cooking_waterのみ。7日分・任意日数・plan_id指定の履歴取得は含めない。
- Firebase認証後、UIDから家庭を解決し、家庭・種類・モード別の最新1件を取得する。家庭IDを入力として受け取らない。未定義queryは共通422とする。
- AI生成、利用回数の予約・確定・解放、課金判定、在庫再割当・再計算・減算を行わない。AI無効時・利用上限到達時・無料移行後も保存結果を閲覧できる。
- 保存内容・調理状態・表示用マスターを同一の読み取り専用DB snapshotで取得する。取得中の置換・調理・マスター更新と混在させず、正常応答には`Cache-Control: no-store`を付ける。

**状態・判定順序**

| 条件 | 応答・画面判定 |
| --- | --- |
| 家庭未初期化 | 404 ACCOUNT_NOT_INITIALIZED |
| 家庭初期化済み・該当提案なし | 200、status=not_created、proposal=null。家族未入力でもこの照会を許可し、生成時の409 FAMILY_NOT_CONFIGUREDとは分ける |
| 最新提案が失効 | 409 SUGGESTION_EXPIRED。失効内容やそれ以前の提案へ戻して返さない |
| 有効な保存済み提案 | 200、status=saved、proposalに保存結果。内側のstatusは生成時のsuccess／partial／not_found |
| 調理済みの候補／食事 | 削除・未成立へ変更せず、is_cookedとcooked_atで区別する。全食調理後も保存結果を返す |

未作成と保存済みの候補なしは別の状態である。未作成の完全な応答：

```json
{"status": "not_created", "proposal": null}
```

**今日の保存済み応答例（完全形・説明用データ）**

```json
{
  "status": "saved",
  "proposal": {
    "plan_id": "700",
    "created_at": "2026-12-17T01:00:00Z",
    "expires_at": null,
    "message": null,
    "kind": "today",
    "mode": "normal",
    "status": "success",
    "suggestions": [
      {
        "suggestion_id": "7001",
        "recipe_id": "101",
        "recipe_name": "主料理の例",
        "servings": 1.0,
        "age_group_counts": {
          "adult": 1,
          "elementary": 0,
          "preschool": 0
        },
        "cooking_minutes": 10,
        "reason": "登録ストックを使う候補です",
        "nutrition_groups": [
          "staple",
          "protein"
        ],
        "no_fire": true,
        "no_cooking_water": true,
        "member_ids": [
          "31"
        ],
        "stock_uses": [
          {
            "stock_id": "201",
            "stock_version": 2,
            "stock_name": "ストックの例",
            "quantity": 2,
            "unit_code": "bag",
            "expires_on": "2026-12-24",
            "expiry_precision": "day",
            "calculation_status": "verified"
          }
        ],
        "additional_ingredients": [],
        "shortages": [],
        "cooking_water_ml": 0,
        "alternatives": [
          {
            "recipe_id": "102",
            "recipe_name": "代替料理の例",
            "servings": 0.8,
            "member_ids": [
              "32"
            ],
            "age_group_counts": {
              "adult": 0,
              "elementary": 1,
              "preschool": 0
            },
            "display_reason": "苦手な方の分だけ変更します"
          }
        ],
        "is_cooked": false,
        "cooked_at": null,
        "snapshot_notice": "対象者・追加材料・不足量・1食の調理水量は提案時の計算情報です。料理名・調理時間・調理条件は現在のレシピマスターです。",
        "rank": 1
      }
    ]
  }
}
```

**3日分の保存済み候補なし応答例（完全形）**

```json
{
  "status": "saved",
  "proposal": {
    "plan_id": "701",
    "created_at": "2026-12-17T01:10:00Z",
    "expires_at": null,
    "message": null,
    "kind": "three_days",
    "mode": "no_cooking_water",
    "status": "not_found",
    "requested_meals": 9,
    "planned_meals": 0,
    "cooking_water_ml": 0,
    "meals": [],
    "unfilled_slots": [
      {
        "day": 1,
        "meal": "breakfast",
        "reason_code": "NO_SELECTION"
      },
      {
        "day": 1,
        "meal": "lunch",
        "reason_code": "NO_SELECTION"
      },
      {
        "day": 1,
        "meal": "dinner",
        "reason_code": "NO_SELECTION"
      },
      {
        "day": 2,
        "meal": "breakfast",
        "reason_code": "NO_SELECTION"
      },
      {
        "day": 2,
        "meal": "lunch",
        "reason_code": "NO_SELECTION"
      },
      {
        "day": 2,
        "meal": "dinner",
        "reason_code": "NO_SELECTION"
      },
      {
        "day": 3,
        "meal": "breakfast",
        "reason_code": "NO_SELECTION"
      },
      {
        "day": 3,
        "meal": "lunch",
        "reason_code": "NO_SELECTION"
      },
      {
        "day": 3,
        "meal": "dinner",
        "reason_code": "NO_SELECTION"
      }
    ]
  }
}
```

**型・必須・nullable**

下表の項目はすべて必須キー。nullableと記載した項目だけnullを許可し、省略とは区別する。IDは正の数字文字列、日時はタイムゾーン付きISO 8601。

| 範囲・項目 | 型・null条件・意味 |
| --- | --- |
| 外側status／proposal | statusはsaved／not_created。proposalは保存済みobjectまたは未作成時のみnull |
| proposal.plan_id／kind／mode | plan_idはstring。kindはtoday／three_days。modeは今日はnormal、3日分は指定した3モードのいずれか |
| proposal.created_at／expires_at／message | created_atはstring日時。expires_atはstring日時またはnull（固定失効日なし）。messageは保存文言stringまたはnull |
| proposal.status | 今日はsuccess／not_found、3日分はsuccess／partial／not_found。調理済み食数や現在庫から再判定しない |
| 今日のsuggestions | array、1〜3候補またはnot_found時[]。rankはinteger 1〜3、rank順。候補数を3件に補完しない |
| 3日分のrequested_meals／planned_meals | integer 9／integer 0〜9。それぞれ旧親データに未保存の場合はnull |
| 3日分のcooking_water_ml | 保存済みの合計調理水integer（0以上）、旧データ未保存時null。各食の水を丸め直して合計しない |
| 3日分のmeals／unfilled_slots | 成立食array／未成立枠array。day（integer 1〜3）・meal（breakfast／lunch／dinner）で9枠を表す。日・朝昼晩順。各未成立枠のreason_codeは保存値（§7-4）。別の理由へ推測し直さない |
| 候補／食事のsuggestion_id／recipe_id／recipe_name | suggestion_idと主料理recipe_idはstring。recipe_nameは現在の共有レシピマスターのstring |
| servings／age_group_counts | servingsは保存済みnumber、人数係数。age_group_countsは主料理の提案時実人数object（adult／elementary／preschool各integer）または旧snapshotのnull。現在家族や係数から推測しない |
| cooking_minutes／nutrition_groups | 現在のレシピマスターによるinteger（0以上）／staple・protein・vegetableのarray。栄養該当なしは[] |
| no_fire／no_cooking_water／reason | 前2項目は現在のマスター由来boolean。reasonは保存済みstringまたはnull |
| member_ids | 主料理の保存対象者IDのarray。snapshotなしはnull。家族削除済みの参照は除き、現在家族全員を入れ直さない |
| stock_uses | 1候補／1食の保存割当array（0件は[]）。型は詳細のstock_uses（§7-5）と同じ。量不明quantity=nullを0にしない。削除済みstock_id=nullでも保存名・数量は維持する |
| additional_ingredients／shortages | §7-5の同名項目と同じ型・意味のarray。確認案内も保存値を基に詳細と共通の表示処理を使用。なしは[]、snapshot自体なしはnull |
| 候補／食事のcooking_water_ml | 当該1食の保存済みnumber（0以上）。未保存はnull。小数は保持し、ここで1ml切り上げをやり直さない |
| alternatives | 保存済み代替array、なしは[]。各要素のrecipe_id／recipe_name／servings／member_ids／age_group_counts／display_reasonはstring／string／number／ID array／人数objectまたはnull／string。名前のみ現在マスター、他は保存内容。同じIDの旧分割行を集約し直さない |
| is_cooked／cooked_at | boolean／string日時またはnull。調理ログありはtrueと初回調理日時、なしはfalseとnull |
| snapshot_notice | 保存計算情報と現在マスターの違いを示すstring。snapshotなしも明示する |

**履歴再現範囲・詳細／調理確定との接続**

- snapshot v2の料理別人数を返し、v1では人数だけnull、snapshotなしでは対象者・追加材料・不足情報・1食水量もnullとする。旧JSONを書き換えない。料理名・調理時間・栄養・設備条件と単位の表示名は現在マスターであり、その過去状態まで再現する契約ではない。
- rootの`member_count`・`water`・`baby_stocks`は、このGETの項目に含めない。提案時の家族総人数・飲料水の容量と現在庫・乳幼児在庫の完全な履歴がなく、現在値で過去の値を補完しないため。3日分の`stock_usage_totals`・計画全体の`shortages`も追加せず、各食の保存割当・不足情報を返す。生成POSTと同じ型への暗黙変換を避け、画面が追加で必要とする情報は§11で判断する。
- `stock_uses[].stock_version`は調理照合用のexpected_stock_version、旧データでは提案時stock_versionを返す。DBの提案時versionは更新しない。手動編集・別計画の在庫変更を追認して値を進めず、現在庫で再割当もしない。
- 詳細は`GET /v1/recipes/{recipe_id}?suggestion_id=...`へ接続する。再取得のis_cooked=falseだけで調理可能と保証せず、作る前の詳細・現在庫確認と、既存のcompleteのversion照合・冪等性・再調理409を維持する。調理済みフラグの追加は調理後の戻り先変更を意味しない。

**エラー**：共通のerror.code／message／details（§10）を使用する。認証不備401 UNAUTHORIZED、認証基盤障害503 AUTH_SERVICE_UNAVAILABLE、家庭未初期化404 ACCOUNT_NOT_INITIALIZED、失効409 SUGGESTION_EXPIRED、不正query422 VALIDATION_ERROR。破損snapshot・不正な家庭外参照・DB障害・Session終了失敗は定型500 INTERNAL_SERVER_ERRORとし、生のSQL・例外・保存内容は出力しない。取得ではAIを呼ばないため、生成の502／504・利用回数429へ変換しない。

### 7-5. GET `/v1/recipes/{id}`（レシピ詳細）

**認証・入力・エラー**：Firebase認証は必須。`suggestion_id`省略時はレシピマスター単体取得で、家庭初期化は不要。指定時は認証UIDから家庭を解決し、その家庭の1候補／1食と主レシピIDの一致を検証する。空のsuggestion_idを省略として扱わない。

| 条件 | HTTP・コード |
| --- | --- |
| recipe_id／suggestion_idが正の半角数字文字列でない、先頭0・改行・空白・bigint上限9223372036854775807超過 | 422 `VALIDATION_ERROR`。`details[].field`は`recipe_id`／`suggestion_id` |
| 正しい形式だがレシピ不存在 | 404 `RESOURCE_NOT_FOUND` |
| suggestion_id指定・家庭未初期化 | 404 `ACCOUNT_NOT_INITIALIZED` |
| 提案不存在・他家庭・主レシピ不一致 | 同じ404 `RESOURCE_NOT_FOUND`。他家庭の存在を開示しない |
| 提案失効 | 409 `SUGGESTION_EXPIRED` |
| 認証なし／不正・認証基盤障害 | 401 `UNAUTHORIZED`／503 `AUTH_SERVICE_UNAVAILABLE` |
| DB障害・不正な家庭外参照・取得／Session終了障害 | 安全な500 `INTERNAL_SERVER_ERROR`。空の詳細へ偽装しない |

**マスター単体の200応答（全キー）**：登録人数分の材料・水量であり、提案対象人数へ換算した値ではない。ID・名前・分量は説明用。

```json
{
  "recipe_id": "901",
  "name": "料理A（説明用）",
  "cooking_minutes": 10,
  "servings": 2,
  "cooking_method": "非加熱",
  "cooking_water_ml": 0,
  "ingredients": [
    {
      "ingredient_id": "1001",
      "name": "魚の缶詰",
      "quantity_text": "1缶",
      "amount": 1,
      "unit_code": "can",
      "from_stock": true,
      "category_major_code": "fish",
      "category_minor_code": "canned_fish_in_oil"
    }
  ],
  "steps": [
    "材料を確認する",
    "盛り付ける"
  ],
  "note": null,
  "can_be_main_meal": true,
  "uses_fire": false,
  "uses_microwave": false,
  "uses_cooking_water": false,
  "tags": [],
  "alternatives": [],
  "suggestion": null
}
```

**提案文脈付きの200応答（全キー）**：`GET /v1/recipes/901?suggestion_id=602`。外側のマスターと、内側の保存済み提案情報を分離する。以下のversion 2は当該1食の調理確定時の照合用versionであり、DBに残す提案時versionを書き換えた値ではない。

```json
{
  "recipe_id": "901",
  "name": "料理A（説明用）",
  "cooking_minutes": 10,
  "servings": 2,
  "cooking_method": "非加熱",
  "cooking_water_ml": 0,
  "ingredients": [
    {
      "ingredient_id": "1001",
      "name": "魚の缶詰",
      "quantity_text": "1缶",
      "amount": 1,
      "unit_code": "can",
      "from_stock": true,
      "category_major_code": "fish",
      "category_minor_code": "canned_fish_in_oil"
    }
  ],
  "steps": [
    "材料を確認する",
    "盛り付ける"
  ],
  "note": null,
  "can_be_main_meal": true,
  "uses_fire": false,
  "uses_microwave": false,
  "uses_cooking_water": false,
  "tags": [],
  "alternatives": [],
  "suggestion": {
    "suggestion_id": "602",
    "recipe_id": "901",
    "kind": "three_days",
    "mode": "no_fire",
    "servings": 1.8,
    "age_group_counts": {"adult": 1, "elementary": 1, "preschool": 0},
    "stock_uses": [
      {
        "stock_id": "101",
        "stock_version": 2,
        "stock_name": "ツナ缶",
        "expires_on": "2027-07-31",
        "expiry_precision": "month",
        "quantity": 1,
        "unit_code": "can",
        "calculation_status": "verified"
      }
    ],
    "alternatives": [],
    "member_ids": [
      "401",
      "402"
    ],
    "additional_ingredients": [],
    "shortages": [],
    "cooking_water_ml": 0,
    "snapshot_notice": "対象者・追加材料・不足量・1食の調理水量は提案時の計算情報です。材料・手順と登録人数分の水量は現在のレシピマスターです。"
  }
}
```

詳細のマスター・提案・割当は同じ読取トランザクションで整合した時点を取得する。これは過去のレシピ本文全体のsnapshotを保証する意味ではない。

**ルート項目**：すべてキー必須。nullableな値も省略しない。

| 項目 | JSON型・null | 意味 |
| --- | --- | --- |
| `recipe_id`・`name` | string・不可 | DB数値IDを文字列化／登録名。seedのcodeで代用しない |
| `cooking_minutes`・`servings` | integer・不可 | 手を動かす登録調理時間0以上（待ち時間を除く）／登録人数1以上 |
| `cooking_method` | stringまたはnull | 登録作り方。提案modeとは別 |
| `cooking_water_ml` | integerまたはnull | 登録人数分の調理水、0以上。提案時の1食量はsuggestion内 |
| `ingredients` | array・不可 | 登録材料。量不明を補完しない |
| `steps` | array of string・不可 | 登録順の手順。画面で順番に番号を付ける |
| `note` | stringまたはnull | 登録注意書き。文面を保持 |
| `can_be_main_meal`・`uses_fire`・`uses_microwave`・`uses_cooking_water` | boolean・不可 | レシピの属性 |
| `tags`・`alternatives` | array・不可 | マスターの食材タグ・直接代替関係。0件は[] |
| `suggestion` | objectまたはnull | マスター単体はnull。指定時は下記1食文脈 |

- `ingredients[]`：`ingredient_id: string`・`name: string`・`from_stock: boolean`はnull不可。`quantity_text: string または null`・`amount: number または null`（既知なら正数）・`unit_code: string または null`・`category_major_code: string または null`・`category_minor_code: string または null`もキー必須。内部DecimalをJSON numberで返し、途中で2桁へ丸めない。
- `tags[]`：`code: string`・`name: string`・`kind: string`（ingredient／flavor／other）・`group_code: string または null`。すべてキー必須。食材タグと家庭の用途タグを混同しない。
- マスターの`alternatives[]`：`recipe_id: string`・`name: string`・`servings: integer`（登録人数、正数）・`cooking_minutes: integer`（手を動かす調理時間、0以上。待ち時間を除く）・`dislike_tag_code: string または null`をすべて返す。取得した直接代替は、個人別に採用済みの代替とは別。

**suggestion内の項目**：すべてキー必須。

| 項目 | JSON型・null | 意味 |
| --- | --- | --- |
| `suggestion_id`・`recipe_id` | string・不可 | 1候補／1食の保存ID・主レシピID |
| `kind`・`mode` | string・不可 | today／three_days、normal／no_fire／no_cooking_water。提案時の値 |
| `servings` | number・不可 | 主料理対象者の係数合計（正数）。外側の登録人数と区別 |
| `age_group_counts` | objectまたはnull | 主料理の提案時の年齢区分別人数。3キーは§7-3と同じ。旧v1／snapshotなしではnull |
| `stock_uses` | array・不可 | **その1食だけ**の保存済み割当。数量・名前・期限を現在庫から再計算しない |
| `alternatives` | array・不可 | `recipe_id: string`・`servings: number`・`member_ids: array of string`・`display_reason: string`・`age_group_counts: object または null`の個人別代替。各キー必須。人数はその代替の提案時対象者だけを集計し、旧v1／snapshotなしではnull。それ以外はnull不可 |
| `member_ids` | array of stringまたはnull | 主料理対象者の家族ID。代替対象者・乳幼児を重複割当しない |
| `additional_ingredients` | arrayまたはnull | `name: string`・`quantity_text: string または null`。両キー必須で、生成APIと同じ型。登録材料のingredient_id等は付けない |
| `shortages` | arrayまたはnull | 材料単位の提案時不足。要素の型は下記。3日分全体のshortagesとは異なる |
| `cooking_water_ml` | numberまたはnull | 主／代替を人数換算した1食の調理水。合計前のDecimal精度を保つ |
| `snapshot_notice` | string・不可 | 提案時情報と現在マスターを区別する案内。欠落snapshotの説明もここに返す |

- 詳細の`stock_uses[]`は§7-3の要素と同じキーを持つ。ただし、保存後の削除による`stock_id: null`、旧データの未保存`stock_version: null`を許可し、現在庫の値で埋めない。`stock_version`が非nullなら**調理確定時の照合用version**を返す（下記、§7-6）。在庫名・期限・精度・個数・単位は提案時の保存値で、期限昇順・同日割当ID昇順・期限nullは最後。`calculation_status`はverified／unknown、unknownのquantityはnull。
- 詳細の`shortages[]`は`name: string`・`missing_quantity: number または null`・`unit_code: string または null`・`calculation_status: string`（verified／unknown）をすべて返す。不足既知は0以上の量、不明はnull。減算包装数として利用しない。
- 詳細の不足・追加材料を画面向けに表示するときも§7-2の表示規則を使う。`missing_quantity`や登録レシピ本来の分量、保存snapshotは表示用の切り上げ値に書き換えない。
- 画面で1食の調理水を1mL単位に丸めて表示しても、APIのnumber・保存snapshotの計算値や、計画合計の計算へ表示値を逆流させない。
- **人数表示の取得範囲**：`suggestion.age_group_counts`と`suggestion.alternatives[].age_group_counts`は、v2のsnapshotに保存した主料理・各代替料理の提案時人数を返す。主料理に代替対象者を含めず、0〜2歳は数えない。旧v1またはsnapshotなしでは明示的nullとし、人数内訳を表示しない。現在の家族情報・`servings`から過去の人数を推測しない。対象者IDの家庭間分離・削除済みIDの非返却と、保存済み人数の履歴保持を区別する。
- **表示用snapshotの整合**：新規提案の`additional_ingredients`と`shortages`は§7-2の集約後も同じ材料・順序で対応させ、生成APIと詳細APIで同じ表示行を使用する。旧snapshotは原因を推測して集約せず、保存済みの重複案内を維持する。再計算・書換えは行わない。
- **旧snapshot互換**：calculation_snapshotがない提案では`member_ids`・`additional_ingredients`・`shortages`・`cooking_water_ml`をすべてnullにし、`snapshot_notice`で未保存と説明する。保存済みで対象なしは[]、確認済み水量0は0。現在の家族・在庫・レシピから過去の値を推測してnullを埋めない。
- `stock_id: null`は削除済み在庫として表示し、架空の在庫IDや減算対象へ置換しない。確定時の消失・version不一致は409（§7-6）。`stock_version: null`の対象も、照合できたとみなさない。
- 確認プレビューは詳細の割当と現在庫を照合して表示できるが、独立した`completion_preview`の完全JSON・専用APIは未定義。**3日分全体の累積使用量を1食の「作った」へ渡さない。**

**永続化・失効**（DB設計§4-13〜4-17）：

- 家庭／kind／modeごとに最新提案へ**原子的に置換**し、今日の候補は全件保持する。提案保存・応答検証・利用回数確定を同じ確定単位で扱い、DB確定前の失敗では旧提案を維持する（§7-7）。正常な候補なしと障害は区別する。
- **固定の有効日数を設けない**。同じ家庭／kind／modeへの新規提案で旧提案を失効させ、家族条件の変更でも既存提案を更新と同じトランザクション内で失効させる。無効化済みの詳細／初回調理は409 `SUGGESTION_EXPIRED`。調理記録から参照される提案は保持し、確定済みの同一内容冪等再送は失効検査より先に保存結果を返す。物理的な保持期間は別の確認事項。保存済み提案の公開GET契約は§7-4を参照する。
- `meal_plan_items.calculation_snapshot`は表示用JSONBで、新規提案は`schema_version: 2`とする。主料理の`member_ids`・`additional_ingredients`・材料単位の`shortages`・1食の`cooking_water_ml`に加え、主料理の`age_group_counts`と、代替料理ごとの`alternatives: [{recipe_id, age_group_counts}]`を保存する。人数は保存前に検証済み対象者IDと提案時の年齢区分から集計し、同じトランザクションの家族情報との整合を検証する。新規提案の代替IDは集約後の各料理と1対1で対応させる。家族の個別情報はIDだけとし、呼び名・生年月日を保存しない。読取時にも認証家庭との関連・家族IDを検証する。schema_versionは保存形式用で、公開レスポンスの追加キーではない。
- **保存形式の互換性**：v1・v2・SQL NULLを読み分ける。旧v1の追加材料・不足・水量・対象者ID・代替分割行は維持し、年齢区分別人数だけnullとする。旧データを書き換えたり、現在の家族情報から人数を補完したりしない。不正なv2・未対応のversionは、人数を0や空にせず定型500 `INTERNAL_SERVER_ERROR`で安全に拒否する。表示用snapshotは認可・在庫減算の正本にしない。
- 保存形式ではDecimal精度を保ち、公開JSONへ変換するときにnumberを返す。数量・versionの正本は`meal_plan_stock_uses`の列であり、表示snapshotから在庫減算しない。提案時`stock_version`を保持し、照合用`expected_stock_version`を分ける。
- `meal_plan_unfilled_slots`は提案時のday・meal・reason_codeを保存する。成立枠との重複禁止と件数整合はAPI責務。計画合計の調理水は各食を合計後1ml切り上げ、snapshotの1食量と区別する。
- レシピ本文・手順全体、飲用水の現在庫・乳幼児在庫等を含む**公開提案JSON全体の履歴再現は保証しない**。外側のマスター情報は取得時点のもの。保存済み提案の公開GETは§7-4、追加の表示情報・画面接続上の確認事項は§11を参照する。

### 7-6. POST `/v1/recipes/{id}/complete`（作った・在庫減算）

単なる `recipe_id` では「誰が何人分を、どの在庫から使用したか」が特定できないため、**画面で確認した提案スナップショット**との対応を必要とする。

**リクエスト**（提案時点で必要な割当をサーバー側が保持する方式の例）：

```json
{
  "suggestion_id": "601",
  "idempotency_key": "completion-unique-key-001",
  "expected_stock_versions": [
    {"stock_id": "101", "version": 1},
    {"stock_id": "102", "version": 3}
  ],
  "bulk_remaining_updates": [
    {"stock_id": "102", "remaining_level": "half"}
  ]
}
```

- **3日分の場合も、各食固有の `suggestion_id` を指定し、その1食の割当だけを確定・減算する**。`plan_id` のみで9食分を一括減算しない。詳細画面で表示した対象・数量・代替と、完了時の参照内容が一致する必要がある。
- 提案IDには対象人数・代替・割当量を結びつける。`idempotency_key`は**今回1回の「作った」操作**に対して発行する。同じsuggestion_idの別キーによる再調理は今日・3日分とも409 `SUGGESTION_ALREADY_COOKED`。同じレシピを改めて作る場合は**新しい提案・suggestion_idと別キー**を使う。同じキーの通信再送は以下の冪等契約を維持する。
- **同じキー＋同じ内容**の再送は最初の確定結果を返し、**同じキー＋異なる内容**は409にする。キーを家庭単位で一意に管理する。DB設計v1.4では `cook_logs` と `cook_log_items` に減算後の個数・version・単位・不足理由を保存する。**`cook_log_items.stock_item_id`は外部キーを持たず、在庫の物理削除後も元のIDを保持する**（DB設計v1.4 §4-17）。これにより同一キー・同一内容の再送時に初回の`stock_id`を再現する。保存した減算後数量・version・単位・理由も含め、初回確定結果を再構成する。
- **冪等再送の順序**：認証・家庭照合の後に、冪等キーに対応する確定済み結果と要求内容の一致を確認する。**一致して確定済みなら在庫versionや提案の失効を再検査する前に元の結果を返す**。内容が異なる場合は409。初回要求に対してのみ現行version／提案有効性を検査する（検査と保存は原子的に行う）。
- **更新対象の完全性**：数管理の減算対象と大袋の残量変更対象を含む**全更新在庫**について expected_stock_versionsを要求し、その集合とちょうど一致させる。減算しない数量不明の数管理在庫は含めず、大袋の残量変更対象は量不明でも含める。同一ID重複・対象外在庫・過不足・本文内矛盾は422 VALIDATION_ERROR、対象在庫の消失・保存された照合用version（後述）／画面のversionと現行版の不一致は409 STOCK_CONFLICT。大袋の更新対象には残量を必須とする。未合意の大袋割当・残量換算ルールは追加しない。
- 提案ID・在庫ID・レシピID・家族メンバーIDはいずれも対象家庭との関連を検証。提案後に在庫や家族条件が変更されていた場合の扱いは**409・再確認を基本**とする。
- **在庫の競合検出**には `stock_items.version`、**二重確定の防止**には家庭ごとに一意な `cook_logs.idempotency_key` を使用する。**在庫複数件の減算・大袋残量更新・調理確定記録は同一DBトランザクション**で行い、途中だけ減った状態を作らない。
- 数で管理する在庫の整数切り上げ対象・集約単位は§7-2に従う。提案時に期限順で割り当てた`meal_plan_stock_uses.quantity`を参照し、レシピ量から再計算しない。負数は不可。量不明の数管理在庫は自動減算・expected_stock_versionsの対象から外し、調理後の手動更新を案内する。大袋は個数を決めず在庫IDを紐付け、`bulk_remaining_updates`で利用者が確認した残量へ更新する。割当が空でも調理確定・記録・再調理防止は行い、`expected_stock_versions: []`で扱う。
- **照合用version**：詳細APIの`stock_uses[].stock_version`は`expected_stock_version`があればその値、旧データでは`stock_version`を返す。画面は最新詳細と現在庫を照合し、実際に更新する対象の`expected_stock_versions[].version`へ渡す。DBの提案時`stock_version`は変更しない。今日のごはんでは照合用versionを追従更新せず、従来どおり提案後の在庫変更を409とする。
- **3日分の連続調理**：調理順は自由。成功した1食の在庫更新前／更新後versionに対し、**同じ家庭・同一計画・未調理・同じ在庫・照合用versionが更新前versionと一致**する割当行だけ`expected_stock_version`を進める。減算・大袋残量更新・調理記録・照合用version更新は同一トランザクション。手動編集・別計画による在庫変更を追認せず409 `STOCK_CONFLICT`とする。次の食事を作る前にその食の詳細と現在庫を再取得する。
- **同時実行の再調理防止**：認証家庭のロックと調理記録照合で同じsuggestion_idを2回減算しない。同じキー・同じ内容の再送を最初に判定し、その後に別キーによる調理済み照合を行う。今日・3日分とも別キーの再調理は409。同じキーで異なる本文は409 `IDEMPOTENCY_CONFLICT`。DBの冪等キー一意制約に加え、家庭内の同時初回操作も直列化する。
- **在庫不足でも、画面の確認ポップアップで各在庫の減算前後・不足量を表示し、利用者が「減らす」を選択した場合に限り在庫を更新する**。「やめる」は更新しない。数管理の在庫は **0まで減算して負数にしない**（例：2袋を3袋分使用すると、2→0袋・1袋不足）。
- **確認ポップアップは更新前に表示する**。確認に必要な割当・要求量・現在量・更新後量・不足量は、提案文脈つき詳細等で取得できるようにする。確定APIは最終操作で呼び出す。実装時にプレビューの最新性を担保し、在庫versionが変わっていた場合は409で再確認させる。
- 調理確定・提案スナップショットの**保存期間**と冪等キーの保持期間は未定。

**200レスポンス例（説明用・初回成功時も再送時も同じ構造）**：

```json
{
  "completion_id": "801",
  "status": "completed",
  "suggestion_id": "601",
  "updated_stocks": [
    {"stock_id": "101", "version": 2, "quantity": 2, "unit_code": "can"},
    {"stock_id": "102", "version": 4, "remaining_level": "half"}
  ],
  "shortages": []
}
```

**在庫不足時に必要な応答項目**：`stock_id`、`requested_quantity`、`actually_deducted_quantity`、`shortage_quantity`、`unit_code`、`reason_code`（例：`INSUFFICIENT_STOCK`／`CALCULATION_UNKNOWN`）。利用者が確認・確定した場合は**実在庫分だけを0まで減算し、成功レスポンスの `updated_stocks` と `shortages` に不足量を含める**。取消時はAPIで更新しない。**数値が未計算ならnullとし、0と偽装しない**。

`409` の具体例：`STOCK_CONFLICT`（在庫版不一致）、`IDEMPOTENCY_CONFLICT`（同じキーで内容違い）、`SUGGESTION_EXPIRED`（提案無効）、`SUGGESTION_ALREADY_COOKED`（同じ1食の別キーによる再調理）。**同じ冪等キー＋同じ内容の確定結果の再送は200で元の結果を返す**。提案・冪等キーの保存期間は未確定（§11）。

### 7-7. レシピ提案回数・利用枠

家庭単位の月間上限は無料30回・ライト60回・ファミリー90回。**試用期間中も通常プランの提案枠を使用し、提案の日間上限は設けない**。日本時間の毎月1日に集計期間を切り替え、月途中の開始でも日割りしない。プラン変更時は、変更後の上限から当月の算入済み回数を差し引く（§8）。

| 提案の結果 | 消費回数 |
| --- | --- |
| 「今日のごはん」で必要な内容が揃い、正常に提案できた | 1回 |
| 「3日分の提案」を正常に返せた | 提案リクエスト全体で1回。料理数・9食の各料理を別々に数えない |
| 在庫不足により7食などの正常な部分提案を返せた | 1回。在庫不足による部分達成と生成失敗を区別する |
| 検索正常・候補0件／0食の`not_found` | 数えず、予約を解放する |
| AIエラー等で提案できない | 数えない |
| 必要な応答内容・形式が揃わない場合 | 数えない。生成途中の失敗だけでなく、生成完了後の形式検証不合格も含む。正常な部分提案の意味ではない |
| 保存済み提案の閲覧・取得済み候補内の切替 | AIを再実行せず数えない |
| 備蓄の買い物リスト | 本利用枠とは別機能で数えない |

§7の既存契約では`not_found`・`partial`も正常なAPI応答として返せる。在庫不足による正常な`partial`は1回と数え、既存の部分達成の表示・JSON・HTTPを変更しない。HTTP 200やJSONの構文が正しいことだけで、提案成功・回数消費を判定しない。0食・候補なしの`not_found`は**非算入・予約解放**。同一生成要求の再送・リトライ時の算入単位は未確定。

**共通の事前予約・確定・解放**（DB設計§4-2b・4-2c）：

- 共通関数`reserve(db, household_id, "recipe", suggestion_kind="today" または "three_days")`でAI前に予約する。家庭行をロックし、**取得後の時刻**でJST当月の確定数と有効予約数を照合する。予約IDは内部のintで返し、予約をcommitしてロックを外す。AI待機中にDB接続や家庭ロックを保持しない。
- `complete(db, household_id, "recipe", reservation_id)`は家庭・ID・reserved・有効期限を条件に1回だけ確定し、内部でcommitする。戻り値はNone。予約なし・確定済み・期限切れならrollbackし409 `RECIPE_RESERVATION_EXPIRED`。生成結果を成功として返さない。
- `release(db, household_id, "recipe", reservation_id)`はreservedだけを削除して内部commitし、対象なしでも正常終了（None）。completedを取り消さない。not_found・AI障害・不正応答・確定前の取消では解放する。
- 提案データ・公開応答を検証してflushした**同じSession**でcompleteを呼び、提案保存と利用回数確定を**1回のroot commit**にする。途中で提案だけcommitしたり、complete前に別トランザクションへ分けたりしない。正常なnot_foundの保存は同じSessionのreleaseとまとめて確定し、利用回数へ算入しない。
- 失敗時はまず未確定の提案トランザクションをrollbackし、停止を確認してから別のSessionで予約を解放する。解放処理が失敗した提案を誤ってcommitしない。DB確定前の失敗は旧提案を維持する。**commit成功後の通信切断・期限到達では確定済み提案や回数を巻き戻さない**。生成再送を自動的に同じ操作とみなす冪等契約は別途確認する。
- 共通`get_quota`はkind・period・limit・used・reserved・remainingを返す。表示用remainingは`max(limit-used,0)`で、有効予約を含む受付可能枠とは別（§8）。

| 条件 | HTTP・エラーコード |
| --- | --- |
| 確定数だけで月間上限到達 | 429 `RECIPE_LIMIT_EXCEEDED` |
| 確定数＋有効な予約で枠不足 | 429 `RECIPE_SLOT_BUSY` |
| 確定時に予約なし・確定済み・有効期限外 | 409 `RECIPE_RESERVATION_EXPIRED` |

上限は共通有料判定による有効プランと`plans.monthly_recipe_limit`を参照し、予約期限は`app_settings.recipe_reservation_minutes`（初期値5分）。記録先は`suggestion_uses`、kindはtoday／three_days、月の帰属は予約時`used_at`のJST、算入はcompletedだけ。試用中も月間枠で、日間上限はない。試用／プラン変更をまたぐ予約と生成再送の詳細は§11に残す。

### 7-8. FastAPI ⇔ Mastra内部接続

これは公開APIと異なる**サービス間契約**。Node **22.22.0**、`mastra/`、`npm start`、ポート4111（ホストへ公開しない）を使用する。Workflowを追加せず、Agent＋検索Tool＋JSON整形の2段階とする。在庫管理APIはMastraに依存させない。

| 方向・エンドポイント | 認証・入力 | 返却・責務 |
| --- | --- | --- |
| FastAPI → `POST http://mastra:4111/internal/v1/meal-proposals` | 専用Bearer（`MASTRA_INTERNAL_TOKEN`）＋`X-Meal-Context`署名トークン、JSON | 原回答`stage1`・整形回答`stage2`・取得結果`search`・`formatted`・`validation`を分ける。数量／保存済み提案の公開応答ではない |
| Mastra → `POST http://backend:8000/internal/v1/recipes/search` | Authorization Bearerに期限付き署名トークン、本文は厳密な`{}` | `candidate_ids`、`recipes`、`alternative_relations`。家庭や検索条件をTool引数・モデルに選ばせない |
| Mastra `GET /health/live` | 外部AIを呼ばない | HTTP稼働時200 |
| Mastra `GET /health/ready` | 外部AIを呼ばない | 必須設定が揃い受付可能なら200、不備なら503。実モデル・DBの疎通保証ではない |

**内部入力・出力（公開JSONと別）**：

- 入力は`kind`（today／three_days）、`mode`、nullableな`cooking_time_minutes`、`members[]`（member_ref・age_group・portion・dislikes）、`stocks[]`（小分類・数量管理・数量／残量・内容量／単位・期限／種別）。内部Decimal量は文字列／nullで搬送する。この表現を公開APIのDecimal型に自動採用しない。
- 内部レシピ検索結果だけをTTL 300秒でRedisに一時保存する。キーは環境・DB・認証済み家庭・`recipe_master_generation`・正規化した小分類集合・mode・`cooking_time_minutes`で分離し、nullと0を区別する。家族・在庫・AI回答・提案データはキャッシュせず、毎回の要求台帳、認証／家庭スコープ確認、既存の出力検証・数量計算・保存処理を維持する。Redis障害・タイムアウト・不正データはDB検索へフォールバックし、DB障害は正常0件として扱わない。
- `recipe_master_generation`は既存`app_settings`のinteger（1〜2147483647）として管理する。seedによるレシピ・材料・タグ・代替関係の更新と同じDBトランザクションで世代を増やし、失敗時は両方をrollbackする。検索は世代行を`FOR SHARE`で読み、検索トランザクション終了まで保持する。キャッシュミスでも同じ世代制御を適用し、異なる世代の結果を混ぜない。世代が未設定・範囲外ならキャッシュを使わずDB検索し、検索時に世代を自動修復しない。正常0件もキャッシュし、ヒット時も要求台帳への取得ID・代替関係の記録を行う。
- 直接SQL・マイグレーションでレシピマスターを更新するときも世代を同一トランザクションで進める。DB復元・世代破損・世代上限時は名前空間を切り替え、旧Redis結果の再利用を防ぐ。名前空間は`APP_ENV`と秘密情報を除いたDB接続先から分離する。具体的な保守手順は[Backend README](../backend/README.md#レシピ検索キャッシュissue-21)を参照する。
- 認証UID・家庭ID・呼び名・メール・トークン・署名鍵をモデル入力へ含めない。メンバーはリクエスト単位の匿名参照`m1`等へ変換し、取得ID・認証・対象者の対応を要求間で共有しない。
- `formatted`は`{"selections": [{"recipe_id": "901", "reason": "理由", "alternatives": [{"recipe_id": "902"}]}]}`という**内部の選択結果**。3日分では各選択にday（1〜3）・meal（breakfast／lunch／dinner）を明記し、配列順から食事枠を補完しない。出力側のmember_refs・人数は許可しない。入力membersの匿名member_refは家庭条件を伝えるため引き続き使用する。公開member_ids・計算量・保存IDとは別であり、これだけで9食の完成と判断しない。
- モデル向けToolの各recipesに付ける`selectable_as_main`は、今回の`candidate_ids`への所属を示すboolean。Backend検索応答・DB・公開JSONへは追加しない。主料理は`candidate_ids`内から、代替は選択した主料理の直接代替関係から選ぶ。`recipes`には代替も含み、マスターの`can_be_main_meal=true`だけで今回の主料理に選択できるとは限らない。
- DB検索のrecipesには登録人数・材料（Decimal amount／null、単位、小分類、from_stock）・タグ（group_code／null）・直接代替関係・設備・調理水・note／nullを含む。IDは数字文字列。主候補と、単に取得した代替の集合を分離する。

**家庭スコープと認証**：署名鍵`MEAL_CONTEXT_SIGNING_KEY`はBackendのみ保持する。HMAC-SHA256、aud・UID・家庭・mode・request_id・iat／expを検証し、有効な要求台帳と現在のUID→家庭所属も照合する。Mastraは署名トークンをヘッダーで中継し、復号や家庭選択の根拠にしない。モデル／クライアントの家庭IDを信用しない。トークンは暗号化ではないため本文・ログへ出さない。

**2段階と検証**：stage1はJSON強制なしでsearchRecipesを実行し提案、stage2は原回答の整形のみ。レシピ取得結果はID・関係照合に使い、欠落した提案を埋める材料にしない。Mastraは取得済みIDの判定とは別に、要求内の主候補集合で主料理の所属を確認し、結果を内部`validation.mainCandidatesValid`で返す。原文・整形・スキーマ・所属の検証を通過した場合だけ`readyForDomainValidation=true`とする。Backendも自身の要求台帳で主候補・直接代替関係を再検証する。主候補外の選択を自動置換・削除して正常応答やpartialに変換しない。両原文は要求内の検証に保持し、本文・プロンプトを診断ログへ記録しない。全文コードフェンスのみNode／Pythonで同じ規則で解釈する。部分抽出・ID補正・数量修正は禁止。JSON構文・schema・内容保持・実取得ID／主候補／代替関係を検証後、Pythonで対象者を導出・安全検証し、自由文で内容保持が検証できない結果を正常採用しない。検索が正常な0件と、Tool未実行・DB／通信障害・不正AI応答を区別する。

**締切・障害・ログ**：処理全体240秒、Mastra2段階全体220秒、検索1回10秒は**暫定値**。Backend全体の生成・検証・保存を共通締切で管理する。単調時計を使い、JSON解析・同期検証後にも確認し、期限を超えた結果を成功扱いにしない。切断／取消・期限をDB処理へ渡して後続SQLを開始させず、SQL制限時間を残り時間へ合わせる。既に実行中の全処理が即時停止する保証はなく、rollback・Session解放を継続する。自動リダイレクト・際限のない再試行は行わない。

対象者検証の診断は固定の`code`・`check`に限定し、実ID・家族や苦手条件・AI回答本文・例外原文を出力しない。例えば内部の`ALTERNATIVE_RECIPIENT_MISMATCH`／`recipient_excess`は対象者照合の失敗分類であり、公開応答は既定の502 `AI_OUTPUT_INVALID`とする。内部診断を新しい公開エラーコードとして返さない。診断項目の詳細は[ログ設計](ログ設計.md)に従う。

空本文は拒否し、`PROPOSAL_TEXT_MISSING`等の内部失敗を候補なしへ変換しない。安全な診断イベントは固定event名・段階・kind・許可値に限定したfinish_reason、文字数・Tool完了数・step数・トークン数／上限などのメタデータだけに限定する。モデル本文・reasoning本文・プロンプト・Tool結果本文・SDK／provider応答丸ごと・認証情報・家庭データは記録しない。診断失敗で元の拒否・予約解放を妨げない。

内部認証不正・設定不足・不正形式・AI障害・締切は定型エラーで区別する。内部エラーコードを公開コードへ無条件に転送しない。DB検索のSession生成・SQL・終了時の例外は安全な500へ変換し、**SQL／パラメータ／例外原文／家庭データをレスポンス・Uvicornログへ漏らさない**。ログを無効化する対策ではない。

| 設定先 | 環境変数名（実値は本書・Git・ログへ記録しない） |
| --- | --- |
| Backend | `MEAL_AGENT_ENABLED`、`MASTRA_GENERATE_URL`、`MEAL_CONTEXT_SIGNING_KEY`、`MEAL_TOTAL_TIMEOUT_SECONDS` |
| Mastra | `BACKEND_RECIPE_SEARCH_URL`、`PORT`、`OPENROUTER_API_KEY`、`MEAL_AGENT_MODEL` |
| 双方 | `MASTRA_INTERNAL_TOKEN`、`MEAL_AGENT_TIMEOUT_SECONDS` |

`MEAL_AGENT_ENABLED=1`のみ有効、0／未設定は無効。無効・設定不足・Mastra停止で生成を受け付けられなければ公開APIは503 `AI_SERVICE_UNAVAILABLE`、不正応答は502 `AI_OUTPUT_INVALID`、処理期限超過は504 `AI_SERVICE_UNAVAILABLE`へ変換する。在庫・家庭・ひな形APIの起動や利用をMastraの稼働に依存させない。OpenRouterキーはMastraへ渡し、既存のBackend写真API用設定は保持する。Frontendへ渡さない。要求台帳はプロセス内のため**Backendは1 worker前提**。複数worker構成での要求台帳の共有方式は未確定。

MastraのHTTPエラーはそのまま公開HTTPステータスへ転送しない。内部502のうち、固定コード`PROPOSAL_TEXT_MISSING`・`TOOL_NOT_EXECUTED`・`SEARCH_RESPONSE_INVALID`で不正応答を特定できる場合は公開502とする。内部504、または内部502の`GENERATION_TIMEOUT`・`SEARCH_TIMEOUT`は公開504とする。原因不明のモデル例外・未知の内部コード・設定／通信障害は公開503を維持し、不正出力と断定しない。公開エラーコードは上記の契約を維持し、内部コード・エラー本文は返さない。

### 7-9. 備蓄の買い物リスト

UI-013の画面接続仕様。献立の材料不足一覧とは別機能で、AI・提案回数を使用しない。在庫一覧と3日分画面の両入口から同じAPIを利用する。Firebase認証・家庭初期化を必須とし、UIDから家庭を特定して読み書きする。

| Method | Path | 責務 |
| --- | --- | --- |
| GET | `/v1/shopping-lists?days=3` | 家庭・日数の保存済み結果だけ取得。自動再計算しない |
| POST | `/v1/shopping-lists` | 明示操作で計算し、家庭・日数ごとの最新結果を保存／上書き |

**入力**

```json
{
  "days": 3
}
```

| API・項目 | 型 | 必須・省略・null | 制約 |
| --- | --- | --- | --- |
| GETのquery `days` | integerとして検証 | 任意、省略時3、null不可 | 3／7 |
| POSTのbody `days` | JSON integer | 必須・null不可 | 3／7。文字列・真偽値・小数は422 |

3日分・7日分の備蓄計算であり、1週間献立の追加ではない。初回表示・再読み込み・日数切替ではGETを使い、「リストを作る」「リストを更新する」の明示操作だけでPOSTする。処理中の二重送信を防ぎ、応答のdaysと表示対象の日数を照合して、遅延応答で別の日数の結果を上書きしない。更新中の通信断は未保存と断定せず、保存済み結果をGETで確認する。

**保存済み結果（GET・POST共通、200）**

```json
{
  "status": "saved",
  "shopping_list_id": "801",
  "days": 3,
  "member_count": 2,
  "total_portion": 1.8,
  "calculated_at": "2026-12-05T10:00:00+09:00",
  "can_recalculate": true,
  "items": [
    {
      "stockpile_group_code": "water",
      "stockpile_group_name": "水・飲み物",
      "amount_unit": "ml",
      "required_amount": 18000,
      "stock_amount": 12000,
      "shortage_amount": 6000,
      "stock_unknown_reasons": []
    },
    {
      "stockpile_group_code": "staple",
      "stockpile_group_name": "主食",
      "amount_unit": "meal",
      "required_amount": 17,
      "stock_amount": null,
      "shortage_amount": null,
      "stock_unknown_reasons": ["bulk_remaining"]
    },
    {
      "stockpile_group_code": "main_dish",
      "stockpile_group_name": "主菜",
      "amount_unit": "meal",
      "required_amount": 17,
      "stock_amount": 10,
      "shortage_amount": 7,
      "stock_unknown_reasons": []
    },
    {
      "stockpile_group_code": "side_dish",
      "stockpile_group_name": "副菜",
      "amount_unit": "meal",
      "required_amount": 11,
      "stock_amount": 11,
      "shortage_amount": 0,
      "stock_unknown_reasons": []
    },
    {
      "stockpile_group_code": "ready_to_eat",
      "stockpile_group_name": "そのまま食べられる物",
      "amount_unit": "times",
      "required_amount": 6,
      "stock_amount": 2,
      "shortage_amount": 4,
      "stock_unknown_reasons": []
    }
  ],
  "unclassified_stocks": [
    {
      "stock_id": "101",
      "stock_name": "分類未設定の商品"
    }
  ]
}
```

数値・IDは説明用。分類可能な在庫で部分計算・保存し、小分類未設定の在庫は`unclassified_stocks`へ別返却する。未分類を0として合算したり、完全な不足なしと断定したりしない。

| 項目 | 型 | 必須・null | 意味 |
| --- | --- | --- | --- |
| `status` | string | 必須・不可 | saved／not_created |
| `shopping_list_id` | string またはnull | 必須・可 | savedは数字文字列、not_createdはnull |
| `days` | integer | 必須・不可 | 3／7 |
| `member_count` | integer | 必須・不可 | 水計算用の実人数 |
| `total_portion` | number | 必須・不可 | 食事係数合計 |
| `calculated_at` | string（date-time）またはnull | 必須・可 | タイムゾーン付きISO 8601。savedは保存日時、not_createdはnull |
| `can_recalculate` | boolean | 必須・不可 | 現在の新規作成／再計算権限。画面だけで認可しない |
| `items` | array | 必須・不可 | savedは全備蓄グループの保存明細、not_createdは[] |
| `unclassified_stocks` | array | 必須・不可 | 分類確認対象在庫。なければ[] |

savedの人数・係数・日時・数量・単位は計算時の保存値を返し、現在の家族・在庫で暗黙に再計算しない。グループ名・表示順は現在のマスターを参照し、過去の名前を再現する保証はしない。can_recalculateは現在の権限であり、保存当時の権限とは別。DB設計§4-18と対応する。

**明細**（`items[]`、すべてキー必須）

| 項目 | 型・null | 内容 |
| --- | --- | --- |
| `stockpile_group_code`／`stockpile_group_name` | string・null不可 | DBマスターのコード・名前 |
| `amount_unit` | string・null不可 | ml／meal／times。保存時の単位 |
| `required_amount` | integer・null不可 | 必要量、0〜9007199254740991 |
| `stock_amount` | integer またはnull | 合算後に切り捨てた在庫量、0〜9007199254740991。不明はnull |
| `shortage_amount` | integer またはnull | max(丸め後の必要量−在庫量,0)、0〜9007199254740991。在庫量不明ならnull |
| `stock_unknown_reasons` | array of string・null不可 | 既知量は[]、不明は1件以上。重複・null要素・空文字を入れない |

| 理由コード | 意味 |
| --- | --- |
| bulk_remaining | 大袋残量を換算できない |
| no_content_amount | 内容量が未登録 |
| unit_mismatch | 単位不一致で換算不能 |

複数理由を勝手に1件へ削らず、`shopping_list_items.stock_unknown_reasons`配列に保存して再取得する。未知のコードは汎用の確認案内で扱う。**公開集計値はJavaScript安全整数の上限9007199254740991以下に制限し、JSON整数を維持する**。IDは数字文字列のまま。DB bigint／内部Decimalの範囲と公開範囲を区別し、丸め・文字列化で超過を隠さない。**超過時の最終HTTP・エラーコードだけは未確定**。当面は安全な定型500 `INTERNAL_SERVER_ERROR`で停止する境界とし、新規の業務エラー契約や入力422を独自に割り当てない。POSTは応答検証をcommit前に行い旧結果を保持し、GETも超過した保存値を公開・書き換えしない。

`unclassified_stocks[]`の`stock_id: string`・`stock_name: string`は必須・null不可。IDは`shopping_list_unclassified_stocks`へ保存し、再表示時も同じ家庭の在庫であることをBackendが検証する。件数は配列長で分かる。削除済み在庫は関連表から消えるため返さない。名前は現在の在庫名であり計算時の商品名履歴ではない。

**未作成（GET、200）**

```json
{
  "status": "not_created",
  "shopping_list_id": null,
  "days": 3,
  "member_count": 2,
  "total_portion": 1.8,
  "calculated_at": null,
  "can_recalculate": true,
  "items": [],
  "unclassified_stocks": []
}
```

この例の人数・係数は現在の家族情報を取得できる場合の値であり、保存結果のsnapshotではない。**家族未入力かつ保存済みもない場合は409 `FAMILY_NOT_CONFIGURED`を優先する**。試用／無料でも同じであり、仮のnot_created応答を作らない。保存済みがあれば現在の家族が未入力でも200 savedを返し、保存時の人数・係数を維持する。未作成を在庫0件・不足なし・通信失敗と混同せず、仮の0人分で埋めない。

**画面状態**

| 状態 | 判定・扱い |
| --- | --- |
| 保存済み・通常 | status=savedで正の不足量あり |
| 未作成 | status=not_created。items=[]を不足なしと解釈しない |
| 不足なし | status=savedで全明細の不足量0、量不明・分類不明なし |
| 一部の量不明 | stock_amount=null、shortage_amount=null。既知行は表示し、不明行は「量が不明／要確認」 |
| 分類確認あり | unclassified_stocksが非空。完全に不足なしとは断定しない |
| 在庫0件 | 現在の在庫一覧の件数から確認。計算時件数は公開JSONへ追加しない。未作成や保存結果の不足なしと同一視しない |
| 家族未入力かつ未保存 | 409 FAMILY_NOT_CONFIGUREDを優先。保存済みの閲覧は維持 |
| 作成・再計算不可 | can_recalculate=false。保存済みは閲覧できる |
| 読込中・通信失敗 | フロント側で管理。再読込を案内し、保存済み結果を消さない |

**計算・在庫選別**

- 仮基準v0.1を利用。食べ物は係数合計×日数×主食3食／主菜3食／副菜2食／そのまま食べられる物1回、水は乳幼児を含む実人数×3000ml×日数。基準・係数・分類対応はDBマスター参照で、API・画面に固定列挙しない。
- Decimalで計算し、必要量は切り上げ、在庫はグループごとに合算後切り捨て、不足は丸め後の差の0下限。水へ調理水を二重加算しない。
- 原則1個＝1食／回。数量0・大袋emptyは既知の0。換算不能な残量あり大袋・容量不明はnull＋理由。
- 冷蔵・冷凍もマスターに従って対象。基準日はJST、期限当日は含め、前日以前の期限切れを除外。小分類を大分類で代用しない。小分類あり・備蓄グループ未設定は集計対象外。
- 小分類未設定は分類確認対象へ分け、分類可能分の部分計算・保存を行う。期限なしは在庫CRUD／DB制約で許可された数量0／大袋emptyだけで、分類可能なら既知の0として扱う。小分類未設定の0／emptyも分類済み0に変換しない。
- グループ名・基準量・対応はDBマスターから取得する。`water`の表示名は「水・飲み物」だが、集計対象は小分類`drinking_water`とのマスター対応に従い、お茶等を大分類から自動加算しない。乳幼児向け備蓄の必要量は独自に決めない。

**保存・認可**

家庭・日数ごとに最新1件を保存し、明示的な再計算で同じ結果を上書きする。MVPで履歴保存は行わない。親・明細・分類確認対象・calculated_atを1トランザクションで更新し、同時再計算を直列化する。取得中に親子が異なる計算回の値にならないようにする。途中失敗時は以前の保存結果を維持する。

§8-2のお試し期間中、または有料機能利用可能な場合だけPOSTを許可する。終了後の無料ユーザーは保存済みGETだけ利用でき、新規作成・再計算は403 PAID_FEATURE_REQUIRED。結果を削除せず、画面を開いただけでは再計算しない。共通有料判定の`paid_features_enabled`をBackendで使用し、Frontendから権限を受け取らない（§8）。

**エラー**

401 UNAUTHORIZED、404 ACCOUNT_NOT_INITIALIZED、422 VALIDATION_ERROR、500 INTERNAL_SERVER_ERROR、503 AUTH_SERVICE_UNAVAILABLEは共通仕様。追加は403 PAID_FEATURE_REQUIRED／409 FAMILY_NOT_CONFIGURED。家族未入力かつ未保存のGETの409優先は確定済み。安全整数の上限超過時だけ最終エラー契約を確認する。未知理由やDB障害を正常な空配列・not_createdに変換しない。

```json
{
  "error": {
    "code": "PAID_FEATURE_REQUIRED",
    "message": "この機能は、お試し期間中か、有料プランで使えます",
    "details": []
  }
}
```

仮基準の見直し、詳細な大袋換算、家族／在庫変更後の再計算案内、安全整数超過時の最終応答は§11に残す。計算時の在庫件数は公開JSONへ追加しない。

## 8. 決済API（Stripeテストモード）

### 8-1. プラン・認証・責務

MVPで表示・新規申込可能なプランは無料`free`とライト`light`（月300円）。ファミリー`family`（月500円）は将来拡張用のマスターであり、新規Checkoutの対象にしない。月払い・自動更新、無料はカード登録不要。年払い・複数アカウント家庭共有等はWANT。解約後も支払済み期間の末日まで利用でき、途中解約の返金はない。プランの上限値・価格はDBマスターを正とし、クライアントの金額・家庭ID・支払済み申告を信用しない。

利用者向けbilling APIはFirebase認証・家庭初期化必須。WebhookだけはFirebase認証の対象外で、Stripe署名を必須検証する。家族条件の入力完了はbilling取得の条件にしない。401／503・家庭未初期化404は共通仕様。

### 8-2. プラン取得・共通有料判定

**GET `/v1/billing/plans`（200）**：表示対象プランを`sort_order`・同順位code順で返す。

```json
{
  "plans": [
    {"code": "free", "name": "無料", "monthly_price_yen": 0, "monthly_photo_limit": 5, "monthly_recipe_limit": 30, "can_checkout": false},
    {"code": "light", "name": "ライト", "monthly_price_yen": 300, "monthly_photo_limit": 30, "monthly_recipe_limit": 60, "can_checkout": true}
  ]
}
```

`plans: array`、各`code: string`・`name: string`・`monthly_price_yen: integer`・`monthly_photo_limit: integer`・`monthly_recipe_limit: integer`・`can_checkout: boolean`は必須・null不可。価格・上限は0以上。例のcan_checkoutは設定済みの場合であり、無料・Stripe設定／price ID未設定ではfalse。これだけで現在の家庭が重複申込できると判断しない。

**GET `/v1/billing/subscription`（200）**：共通判定の結果を返す。

以下は2026-12-11 20:00（JST）に登録した時点の例。

```json
{
  "plan_code": "free",
  "is_trial": true,
  "trial_ends_at": "2026-12-25T23:59:59+09:00",
  "trial_days_left": 14,
  "paid_features_enabled": true,
  "current_period_end": null,
  "billing_available": true,
  "cancel_at_period_end": false
}
```

| 項目 | 型・null | 意味 |
| --- | --- | --- |
| `plan_code` | string・不可 | 現在有効なプランコード。期限切れ／期限未設定の有料プランはfree |
| `is_trial` | boolean・不可 | 試用日数が正で、登録日時以上・試用終了日時以下か |
| `trial_ends_at` | date-time string・不可 | 登録日のJST日付に`app_settings.trial_days`（初期値14）を加えた日の23:59:59（JST）。日数0なら登録日時 |
| `trial_days_left` | integer・不可 | 試用中は最終日のJST日付と現在のJST日付の差。最終日は試用中でも0、試用期間外も0 |
| `paid_features_enabled` | boolean・不可 | 有効な有料期間中または試用中。Backendが機能認可に利用 |
| `current_period_end` | date-time stringまたはnull | 有効な支払済み期間の終了日時。freeではnull |
| `billing_available` | boolean・不可 | 決済設定の可用性。paid_features_enabledや個別プランのcan_checkoutと別 |
| `cancel_at_period_end` | boolean・不可 | 解約予約の表示。既定false。有効な有料期間中に限り保存された解約予定を反映し、無料・期限切れではfalse |

レスポンスは全キーを返す。cancel_at_period_endのスキーマ上の既定値はfalseで、省略やnullで解約状態を表さない。GETに加え、Checkout sync・契約sync・解約取消の200も同じSubscriptionResponseを返す。日時はタイムゾーン付きISO 8601。試用日数は`app_settings.trial_days`を参照する。登録日（JST）も利用でき、その翌日から設定日数を数え、最終日の23:59:59（JST）まで有効とする。日数が正の場合の判定は`trial_started_at <= now <= trial_ends_at`。日数0は試用なしで、`is_trial=false`・`trial_days_left=0`とする。

残日数は経過時間の切り上げではなくJSTの日付差で数える。14日設定なら登録日は14、翌日は13、最終日は0となる。`trial_days_left=0`だけで試用終了と判断せず、`is_trial`と`paid_features_enabled`を使う。有料は`current_period_end`があり`now < current_period_end`の場合だけ有効で、境界時刻で失効する。期限未設定で有料を無期限に許可しない。試用中のplan_codeがfreeでもpaid_features_enabledはtrueになり得る。

買い物リスト作成／再計算と用途タグの付与／解除／変更はこの共通判定を使い、不可なら403 `PAID_FEATURE_REQUIRED`。共通の利用者向けmessageは「この機能は、お試し期間中か、有料プランで使えます」、detailsは[]とする。試用終了後の保存済み買い物リスト閲覧・既存タグの閲覧／絞り込みは無料。Frontendの判定は表示補助であり、サーバーの認可を置き換えない。

### 8-3. Checkout・解約・契約同期

**POST `/v1/billing/checkout-sessions`**：本文の入力はplan_codeだけ。価格・household_id等の未知キーは422。

```json
{"plan_code": "light"}
```

`plan_code: string`は必須・null不可・1〜20文字。新規申込対象はlightのみ。サーバーがDBのprice IDと家庭を照合してStripe Checkoutを作り、200を返す。

```json
{"checkout_url": "https://checkout.stripe.com/example-session"}
```

`checkout_url: string`は必須・null不可で、Stripeから取得したHTTPSの遷移先。説明用URLは実際にアクセスするものではない。金額・price ID・Stripe秘密鍵をクライアントから渡さない。家庭との関連をサーバー側のclient_reference_id／metadataで保持する。

**POST `/v1/billing/checkout-sessions/{session_id}/sync`**：決済後画面から本文なしで呼び、サーバーがStripeへ結果・契約を照会する。確認済みの完了・支払済みだけ契約と期限を反映し、未完了なら更新しない。200は§8-2のsubscriptionと同じ全キーを返す。別家庭のsessionを適用せず、不存在と区別しない。URL到達や画面の状態だけで有料化しない。syncとWebhookのどちらが先でも契約整合を保つ。

**戻り先・決済エラー**

Checkoutの戻り先は`APP_BASE_URL`配下の`/plans/success?session_id=...`と`/plans/cancel`。戻り先への到達だけでは契約を更新しない。

| 条件 | HTTP・コード |
| --- | --- |
| 有料利用期間中の再申込 | 409 `ALREADY_SUBSCRIBED` |
| 申込対象外のプラン | 422 `PLAN_NOT_AVAILABLE` |
| 決済設定不足 | 503 `BILLING_NOT_CONFIGURED` |
| Stripeとの通信・応答異常 | 502 `BILLING_SERVICE_UNAVAILABLE` |
| syncの不正形式・不存在・他家庭のsession | 同じ404 `CHECKOUT_SESSION_NOT_FOUND`。不正形式はStripeへ送信しない |

応答は§10の共通JSONとし、Stripeの例外原文・署名・鍵を返さない。解約後の古いsyncが新しい契約を上書きしないための再照合条件は§11に残す。

**解約・解約取消・契約同期**

以下の3つは本文なしのPOST。認証UIDから家庭を解決し、保存済みのStripe顧客ID・契約IDを使う。クライアントが家庭・契約番号・終了日時を指定する契約は設けない。決済設定不足は各処理に先立ち503とし、Stripeからの例外原文・秘密情報は公開しない。

**POST `/v1/billing/portal-sessions`（200）**：認証家庭のStripeカスタマーポータルの解約フローを作り、遷移先を返す。URL取得だけでは解約確定やDB更新を行わない。

```json
{"portal_url": "https://billing.stripe.com/example-session"}
```

portal_urlはstring・必須・null不可で、Stripeから取得したHTTPSのURL。戻り先はAPP_BASE_URL配下の`/plans?from=portal`。Stripe側で解約を確定後、契約syncで結果を反映する。顧客IDまたは契約IDがなければ409 NO_BILLING_ACCOUNT、保存状態が既に解約予定なら409 ALREADY_CANCELING。Stripe設定または戻り先設定が不足すれば503 BILLING_NOT_CONFIGURED、Stripe通信・URL応答異常は502 BILLING_SERVICE_UNAVAILABLE。

**POST `/v1/billing/subscription/sync`（200）**：保存された契約番号でStripeの現在の契約を照会し、Webhookと共通の反映規則で更新したうえで§8-2の全キーを返す。契約番号がない場合はStripeを呼ばず既存状態を返す。Stripe InvalidRequestErrorの場合も既存状態を返し、独断で無料化・契約番号削除をしない。設定不足の503は契約番号なしより先に判定し、その他のStripe障害は502とする。Checkout sessionのsyncの404と、この既存状態を返す200を混同しない。

**POST `/v1/billing/subscription/resume`（200）**：解約予定を取り消す。保存済み契約番号がない、または解約予定でなければ409 NOT_CANCELING。Stripeのcancel_at_period_end、またはcancel_atだけが設定された予約の取消に対応し、Stripeから取得した結果を反映して§8-2の全キーを返す。設定不足は503、Stripe障害は502で、失敗した取消を成功として扱ったり既存の解約予定を消したりしない。

**解約予約反映後の共通応答例（全キー）**：試用終了後の有効なライトプラン、2027-01-05時点の説明用データ。

```json
{
  "plan_code": "light",
  "is_trial": false,
  "trial_ends_at": "2026-12-25T23:59:59+09:00",
  "trial_days_left": 0,
  "paid_features_enabled": true,
  "current_period_end": "2027-01-17T00:00:00Z",
  "billing_available": true,
  "cancel_at_period_end": true
}
```

解約取消後は同じ有効期間・有料権限を維持し、cancel_at_period_end=falseとなる。予約中も支払済み期間終了までは有料であり、このフラグだけで利用不可にしない。

| 状態（試用終了後の例） | plan_code／current_period_end | cancel_at_period_end／paid_features_enabled |
| --- | --- | --- |
| 有効なライト契約 | light／保存された有効期限 | false／true |
| 解約予約を反映 | light／有効期限を維持 | true／true |
| 解約取消を反映 | light／有効期限を維持 | false／true |
| 契約終了、または有効期限到達 | free／null | false／false |

期限到達時のGETは共通有料判定を返すもので、閲覧によるDB書換えを意味しない。契約終了の通知／照会結果を反映すると、家庭のplan_code・期限・解約予約・契約番号を更新する（§8-4）。

| 操作・条件 | HTTP・コード |
| --- | --- |
| portalでStripe顧客IDまたは契約IDなし | 409 NO_BILLING_ACCOUNT |
| portalで既に解約予定 | 409 ALREADY_CANCELING |
| resumeで契約IDなし、または解約予定ではない | 409 NOT_CANCELING |
| 決済設定不足（portalでは戻り先設定も必要） | 503 BILLING_NOT_CONFIGURED |
| Stripe通信・応答異常 | 502 BILLING_SERVICE_UNAVAILABLE |

共通のerror.code／message／detailsを使用する。上の3つの409はそれぞれ「解約できる有料プランがありません」「もう解約の手続きがすんでいます」「解約の手続きはされていません」とし、detailsは[]。503／502は「今は支払いができません。時間をおいて、もう一度お試しください」、detailsは[]。契約syncのInvalidRequestError時の200は前述の例外として維持する。

### 8-4. Stripe Webhook

`POST /v1/billing/webhook`はJSON化する前のraw bytesと`Stripe-Signature`で署名を検証する。イベントIDを一意に保存し、同一イベント再送で二重更新しない。契約状態の反映と処理済み記録は同一トランザクションで行い、失敗時はrollbackする。正常受付・重複受付とも200 `{"received": true}`とし、未知イベントで任意の家庭・プランを変更しない。

Stripeの契約・顧客・家庭参照を照合し、DBのprice IDでプランを決める。契約更新の通知ではcancel_at_period_end=true、または正のcancel_atを解約予約として反映し、取消時はfalseへ戻す。共通の契約反映規則を契約sync・resumeでも使用する。契約終了後は家庭をfree・current_period_end=null・cancel_at_period_end=falseへ更新し、契約番号をクリアする。Stripe顧客番号は保持し、再申込で新しい契約を受け付けられるようにする。通知と現在の契約の対応を照合する。解約後の古いsyncの再照合条件は§11に従う。価格・機能認可は通知を受けたという事実だけで決めない。

署名不正は400 `WEBHOOK_SIGNATURE_INVALID`、payload不正は400 `WEBHOOK_PAYLOAD_INVALID`、設定不足は503 `BILLING_NOT_CONFIGURED`を§10の共通JSONで返す。Webhook本文・署名・秘密情報・Stripe例外原文をログへ記録しない。

### 8-5. 利用回数・通知

**写真読み取り利用枠**：すべて家庭単位で扱う。

| 適用条件 | 写真の上限 | 集計期間・リセット |
| --- | --- | --- |
| 無料（`free`）・試用期間外 | 月5回 | 日本時間の毎月1日 |
| ライト（`light`）・試用期間外 | 月30回 | 日本時間の毎月1日 |
| ファミリー（`family`）・試用期間外 | 月100回 | 日本時間の毎月1日 |
| §8-2のお試し期間 | 日30回。通常月間枠には算入しない | 日本時間の午前0時 |

月途中の契約開始でも日割り計算しない。プラン変更時は**変更後プランの月間上限から当月の算入済み回数を差し引く**。上限に達していれば追加の利用枠はない。試用中の写真利用を、試用終了後の通常月間利用へ遡って算入しない。回数上限に達しても手入力登録は利用できる。

設定値は1か所で管理し、コードに散在させない。通常月間値はDB設計v1.4の`plans.monthly_photo_limit`、試用の日間値・日数は`app_settings`と対応する。試用中だけ`is_counted=false`として日間集計する方式も定義済み（§6-2）。ファミリーの無制限・非算入や試用の無制限は、現在の仕様ではない。

入力候補が正常に返る場合のみ、対象の日間／月間枠で1回を確定する。`unreadable`・AIエラー・予約期限切れでは消費しない。家庭単位の予約、確定時の有効期限確認、409と429の区別は§6-2を正とする。

**レシピ提案の利用枠（要件定義v0.8）**：無料・月30回、ライト・月60回、ファミリー・月90回。試用中も通常枠で数え、提案の日間上限はない。写真の試用日間枠と分けて扱う。回数消費の条件と、事前予約方式の残件は§7-7を参照する。

利用枠・確定回数・表示用残数は下記GET `/v1/billing/usage`、試用残日数は§8-2のsubscriptionで取得する。家族条件入力後の試用案内ポップアップを1回だけ表示し、在庫一覧・写真登録画面で残り日数を表示する既存方針は維持する。

**残り回数の1行表示（DB設計v1.7 §4-2d・画面設計v0.9）**：既存のGET `/v1/billing/usage`のperiod・limit・remainingを使用し、通知専用のJSONや既読APIは設けない。プラン画面の利用数と、回数を使う画面の残数表示を区別する。

| 表示対象 | 条件・文言 |
| --- | --- |
| 写真で登録・day枠 | 常時「お試し期間中｜今日のこり〇回」を1行表示 |
| 写真で登録・month枠 | 常時「今月のこり〇回」を1行表示 |
| 今日のごはん・災害時のメニュー | remainingがceil(limit / 10)以下の場合だけ「今月のこり〇回」を1行表示。試用中も月間枠が対象 |
| limitが0以下、または利用数取得失敗 | 表示しない。取得失敗を残数0として補完しない |

無料月30回なら3回以下、ライト月60回なら6回以下が表示例であり、閾値をプラン名から固定しない。残数0も1行表示の対象だが、既存の使い切りエラー・プラン案内とは別の表示である。写真読み取り／提案の結果が変わったらGETを再取得し、回数集計・予約／確定の契約は変更しない。

旧来の20・10・5等のしきい値、3・1回での月1回ポップアップ、usage_noticesによる既読管理は、現行の1行表示には使用しない。既存のDB表・列の存在を公開通知契約と解釈せず、拡張時の通知JSON・既読APIは§11の検討事項とする。

**GET `/v1/billing/usage`**：Firebase認証・家庭初期化必須。認証家庭の確定回数だけを返し、読み取りで予約・再計算・Stripe呼出しを行わない。

```json
{
  "photo": {"period": "day", "limit": 30, "used": 1, "remaining": 29},
  "recipe": {"period": "month", "limit": 30, "used": 12, "remaining": 18}
}
```

ルートのphoto／recipeはobject、各`period: string`（day／month）・`limit: integer`・`used: integer`・`remaining: integer`はすべて必須・null不可、数値は0以上。試用中の写真だけdayで、それ以外とレシピはmonth。`used`はcompletedだけ、`remaining=max(limit-used,0)`で**処理中予約を引かない表示用の残数**。予約による受付枠不足は残数が正でも429 SLOT_BUSYになり得る。上限は共通の有効プラン・app_settingsから取得し、家庭外情報を返さない。

**期限のお知らせと利用回数通知は別**：期限のお知らせは**アプリ内がMVP**（FR-005）。備蓄状況カードに期限切れ・期限が近い在庫の件数を表示する。**期限なし・数量0・大袋emptyは件数から除外**する（期限が残っていても0／emptyなら除外）。在庫一覧から消すという意味ではない。プッシュ通知・メール・カレンダーはWANT、将来のファミリープランへの組み込みは未確定。通知取得のエンドポイント・JSONは未確定。

## 9. 設計上の責務分担

各コンポーネントの責務を示す。APIごとの入出力・制約は各詳細節、未確定仕様と資料間の差は§11を参照する。

| コンポーネント | 責務 | 境界 |
| --- | --- | --- |
| フロントエンド | Firebaseトークンの取得、入力候補の確認・修正、項目別エラーと不足量の表示、調理確定前の確認 | 家庭ID・減算量・利用権限を画面だけで確定しない |
| FastAPI公開API | 認証・家庭スコープ、入力検証、利用枠制御、公開応答の構成 | 内部通信JSONやAI回答を無検証で公開しない |
| Mastra Agent・整形 | Tool取得レシピから候補・代替と理由を選び、原回答を保持してJSONへ整える | 不足値・IDの補完や数量・水量の確定をしない（§7-8） |
| レシピ検索Tool・検索サービス | DBマスターと小分類・調理条件による候補／直接代替の取得 | 候補なしと障害を区別。取得だけで家族適合・全量充足を保証しない |
| 数量・水量・備蓄計算 | Decimalによる人数換算・必要量・累積在庫割当・不足量・水量の確認 | 不明量を0に置き換えず、未確定の換算・丸めを推測しない |
| 保存・調理確定 | 提案割当の保持、version照合、冪等結果の再現、原子的な在庫更新 | 詳細と確定で別の割当を作らない。確定済み再送は保存結果を優先（§7-5・7-6） |
| DB・マスター | データ型、参照・一意・CHECK制約、計算基準の保管 | 家庭認可と公開契約の整合はAPI側でも検証する |
| 内部通信・キャッシュ | サービス認証・署名・要求単位のスコープ・締切・秘密情報保護 | 公開認証と分離し、認証情報や家庭固有結果を要求間で混在させない |

## 10. 共通エラーレスポンス

### 10-1. エラーレスポンス形式

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "入力内容を確認してください",
    "details": [
      {"field": "quantity", "message": "0以上999以下で入力してください"}
    ]
  }
}
```

**共通エラー形式**：失敗時は原則 `error.code`（機械判定）・`error.message`（利用者向け）・`error.details[]`（項目別の検証内容）を返す。`details.field` はネスト項目を表せるパス（例 `members[1].age_group`）とする。FastAPIのリクエスト検証エラー（422）は、独自バリデーションと同じ **`VALIDATION_ERROR` の共通JSON** に変換する。`details[].field` は入力フィールドへのパス、`details[].message` は表示できる簡潔な文とする。トークン・画像本文・秘密鍵・不要な個人情報をログへ残さない。

**項目パス変換**：`loc`の先頭の入力元（`body`／`query`／`path`／`header`／`cookie`）だけを除き、`members[1].age_group`のようなパスへ変換する。途中の項目名が`body`・`path`等でも保持する。

**モデル全体エラーの確認事項**：`model_validator`などで項目を一意に特定できない場合の`details[].field`・件数・文言は未確定。空文字を正式な契約とはせず、項目を特定できる場合の割り当て・複数項目への通知も含めて整理する。通常の項目パス変換とは分ける。

| `error.code` | 画面に必要な区別 | 想定HTTP |
| --- | --- | --- |
| `VALIDATION_ERROR` | フォームの項目別エラー（`details.field` を参照） | 422 |
| `RECIPE_LIMIT_EXCEEDED` | レシピ提案の月間上限に到達。処理中の予約による枠不足とは区別する | 429 |
| `RECIPE_SLOT_BUSY` | 有効な処理中予約で空き枠がない。確定上限到達と区別 | 429 |
| `RECIPE_RESERVATION_EXPIRED` | 予約なし・確定済み・期限切れで確定不可。成功応答せずrollback、未確定予約を解放 | 409 |
| `FAMILY_NOT_CONFIGURED` | 計算・生成に必要な家族情報が未入力。買い物リストGETは家族未入力かつ未保存の場合にnot_createdより優先 | 409 |
| `PAID_FEATURE_REQUIRED` | 買い物リスト作成／再計算・用途タグ付与／解除／変更の権限不足。「この機能は、お試し期間中か、有料プランで使えます」。保存済み閲覧・タグ閲覧／絞り込みは残す | 403 |
| `PHOTO_LIMIT_EXCEEDED` | 適用される写真の日間／月間上限に到達。手入力登録は利用できる | 429 |
| `PHOTO_SLOT_BUSY` | 処理中の有効な予約枠により空きがない。確定分による上限到達と区別する | 429 |
| `PHOTO_RESERVATION_EXPIRED` | 予約が期限切れ。回数を消費せず「読み取りの有効期限が切れました。もう一度お試しください」。再試行時は空き枠確認と新規予約 | 409 |
| `STOCK_CONFLICT` | 一覧・詳細を再取得して再確認する | 409 |
| `SUGGESTION_EXPIRED` | 新規提案・家族変更で失効。提案を更新してから再操作する | 409 |
| `SUGGESTION_ALREADY_COOKED` | 同じsuggestion_idを別キーで再調理しない。もう一度作る場合は新規提案 | 409 |
| `INSUFFICIENT_STOCK` | 確認画面に不足量を表示し、利用者の確定後は0を下限に減算。競合時は再確認 | 正常確定時は200の `shortages`（在庫競合は409 `STOCK_CONFLICT`） |
| `AI_OUTPUT_INVALID` | 提案結果を採用できない。期限種類NULL（`EXPIRY_ELIGIBILITY_PENDING`）と`estimated`（`ESTIMATED_EXPIRY_POLICY_PENDING`）の計算採否保留を含め、原因は内部診断（§7-2）で区別し、通常の候補なしへ変換しない。内部コード・理由コードは公開しない | 502 |
| `AI_SERVICE_UNAVAILABLE` | AIサービス障害。応答タイムアウトはHTTPで区別する | 503／504 |
| `UNAUTHORIZED` | ログインし直す案内 | 401 |
| `AUTH_SERVICE_UNAVAILABLE` | Firebaseの証明書取得失敗・サービス利用不可。「ログインの確認ができません。少し待ってからもう一度お試しください」と案内し、401と区別する | 503 |
| `ACCOUNT_NOT_INITIALIZED` | 家庭初期化APIの実行へ誘導 | 404 |
| `INTERNAL_SERVER_ERROR` | 予期しない内部エラー／DB障害。内部情報を返さず「うまくいきませんでした。時間をおいて、もう一度お試しください」、`details: []` | 500 |
| `RESOURCE_NOT_FOUND` | データなし・他家庭データの存在を開示しない | 404 |
| `IDEMPOTENCY_CONFLICT` | 同じ操作キーで別内容が送られた | 409 |
| `NO_BILLING_ACCOUNT` | 解約画面の作成に必要なStripe顧客・契約がない | 409 |
| `ALREADY_CANCELING` | 解約画面を作成しようとしたが、既に解約予定 | 409 |
| `NOT_CANCELING` | 解約取消対象の契約・解約予定がない | 409 |
| `BILLING_NOT_CONFIGURED` | 決済設定不足。契約なしを返す処理より先に判定する場合は§8-3に従う | 503 |
| `BILLING_SERVICE_UNAVAILABLE` | Stripe通信・応答障害。例外原文を返さない | 502 |

正常なnot_found・partialと、不足・量不明の表示はHTTP障害と区別する（§7-2）。買い物リストの安全整数超過時は値を公開せず旧結果を保持する。最終HTTP・コードは未確定で、定型500は当面の安全境界（§7-9）。入力エラー422へ自動的に置き換えない。

| HTTP | 用途・例 |
| --- | --- |
| 200 | 取得・更新・正常な候補なし／提案の部分達成 |
| 201 | 新規在庫登録、初回家庭作成等 |
| 204 | 在庫削除 |
| 400 | 不正なリクエスト形式 |
| 401 | 未認証・トークン不正 |
| 403 | アカウントの機能権限不足など、存在を秘匿する必要のない権限エラー |
| 404 | リソースが存在しない・他家庭のリソース・未初期化（エラーコードで区別） |
| 409 | 同時更新、冪等キー不一致、提案失効、再調理禁止、家族未入力、写真／レシピ予約期限切れ等 |
| 413 | 画像サイズの上限超過 |
| 415 | 非対応の画像形式 |
| 422 | 入力形式・条件付きスキーマ違反 |
| 429 | 写真の上限（`PHOTO_LIMIT_EXCEEDED`）・予約枠不足（`PHOTO_SLOT_BUSY`）、レシピ提案の月間上限（`RECIPE_LIMIT_EXCEEDED`）。処理中の提案予約の枠不足は429 RECIPE_SLOT_BUSY |
| 500 | 内部エラー（`INTERNAL_SERVER_ERROR`）。SQL・秘密情報などを返さない |
| 502/503 | 食事提案は502 AI_OUTPUT_INVALID／503 AI_SERVICE_UNAVAILABLE。決済連携の障害等は個別契約。認証基盤は503 AUTH_SERVICE_UNAVAILABLEで区別する |
| 504 | AI処理タイムアウト。AI_SERVICE_UNAVAILABLEで返し、認証基盤の503とは区別 |

各API固有の境界値・冪等性・利用枠・保存時の扱いは§3〜§8の詳細契約に従う。共通エラー一覧だけで個別APIの成功・失敗条件を置き換えない。

## 11. 未確定仕様・関連資料との境界・更新履歴

### 11-1. 未確定仕様・確認事項

以下は本文の確定契約に追加判断が必要な範囲と、既知の制約に対する今後の検討事項である。「対応見送り」とした制約は現行動作として残っており、解消済みを意味しない。既存の認証・入力検証・計算・拒否条件は維持する。発表時の回避策は§7-2の運用方針を参照する。

| 項目 | 判断が必要な範囲 | 参照 |
| --- | --- | --- |
| 複数種類の代替料理への割当 | 同一食に異なる代替IDが複数ある場合の振り分けは未対応。優先規則を暗黙に決めず502で拒否する。同一代替IDの集約とは区別し、将来の選択・割当規則を整理する | §7-2・7-8 |
| 自由入力の苦手食材 | **既知の制約・対応見送り**：食事提案での照合は未対応で、条件により502となる。登録・保存契約は維持。今後の照合範囲、AI補助のON／OFF・障害時の文字一致等は未確定 | §5-2・7-2 |
| その他の苦手条件・レシピ | グループ照合、独立レシピの組合せ、調味料以外をfrom_stock=falseとする範囲 | §5-2・7-2 |
| 乳幼児 | 全員乳幼児時の提案、離乳食・ミルクの必要量換算、乳幼児向けのAI説明文をコード上の対象者・在庫と照合する範囲。通常食係数0・通常食への割当禁止・備蓄水は実人数という規則は維持 | §7-2・7-4 |
| 材料と備蓄品の代用 | **既知の制約・対応見送り**：牛乳／豆乳（long_life_milk_and_soy_milk）、種類・味付けの異なるアルファ米（alpha_rice）は同一小分類のため意図しない代用割当が起こり得る。小分類の分割・商品単位の照合は今後の検討事項。その他の商品も原材料・味付け・調理方法の違いをどこまで代用可能とするかは未確定で、小分類一致だけで商品単位の適合を保証しない | §7-2 |
| 数量・在庫割当 | 箱などその他の包装・単位の換算、材料量の最終丸め、調理水の物理減算、estimated・期限なし在庫の提案採否と優先順位 | §7-2・7-6 |
| 期限種類の計算採否 | **未解決・チーム合意待ち**：在庫APIは日付ありの`expiry_type=null`と`estimated`を登録できる。これらが提案材料計算に使われると、前者は内部理由`EXPIRY_ELIGIBILITY_PENDING`、後者は`ESTIMATED_EXPIRY_POLICY_PENDING`となり、共通の内部診断`stage=calculation`・`internal_code=CALCULATION_POLICY_PENDING`を経て公開502 `AI_OUTPUT_INVALID`となる。採用／除外・確認案内の条件は未合意で、登録可能であることは提案計算で正常利用できることを意味しない。画面初期値で既存データやBackendの課題が解消したとは扱わず、登録契約も変更しない | §3-1・7-2・10 |
| 未成立理由 | 公開reason_codeごとの厳密な原因判定。NO_SELECTIONから在庫不足を推測しない | §7-4 |
| 保存済み提案・画面復帰 | 公開GETの現行契約は§7-4。画面復帰・遷移・保存人数表示への接続、GETにない家族総人数・水の備え・乳幼児在庫・計画全体集計の表示範囲と取得元。追加項目・時期は未確定。現在値から過去値を推測せず、生成POSTを暗黙に再実行しない | §7-3〜7-5 |
| 保持・調理確認 | 提案履歴・冪等キーの物理的保持期間、確認プレビューの専用schema／API | §7-5・7-6 |
| 提案予約の境界 | 同一生成要求の再送・リトライの冪等単位、試用／プラン変更やJST集計期間をまたぐ処理中予約 | §7-7 |
| 買い物リスト | 安全整数上限超過時の最終HTTP・エラーコード、家族／在庫変更後の再計算案内、未合意の詳細換算。現行の超過時定型500・旧結果保持は§7-9に従う | §7-9 |
| 写真 | 画像形式・容量の詳細と個別コード（§6の既定入力エラーを除く）、再試行情報・処理時間上限、estimated候補の追加条件、試用終了／プラン変更をまたぐ予約 | §6 |
| 決済 | 解約後の古いCheckout sessionをsyncした場合の、現在契約との再照合条件 | §8-3 |
| 利用数・期限の通知の拡張 | 現行の残数1行表示は§8-5。将来のポップアップ・既読管理・通知専用JSON／エンドポイント、外部通知の詳細は未確定。現在の利用数GETを未確定へ戻さない | §8-5 |
| 選択肢マスター | stock-optionsの必須マスター未投入時の応答 | §4-1 |
| 手入力の小分類AI | MVP必要性、認証・入力制約・完全JSON・障害コード | §4-3 |
| 共通エラー | 項目を一意に特定できないモデル全体エラーのdetails.field・件数・文言、API横断のURL ID規則。各APIの既定契約は維持 | §3-3・7-5・10 |
| 内部検索の一貫性 | 複数テーブルをまたぐ検索snapshotと呼出元トランザクションの保証範囲、複数worker時の要求台帳共有 | §7-8 |

### 11-2. 関連設計書との境界

- **DB設計v1.7**と、家庭外リソースの404、新規大袋empty、調理時間、個数単位の物理消費、検索キャッシュ世代、年齢区分別人数の規則を共有する。
- **人数・表示snapshot**：主料理・代替料理の提案時人数をv2で保存し、詳細でもその値を返す（§7-5）。DB設計§4-14の応答時のみの人数集計・現在家族による詳細表示の説明とは異なるため、保存形式と表示責務の記載を合わせる必要がある。DBの表・列・マイグレーションは追加しない。
- **画面設計**：生成結果の主料理・代替料理の人数表示にはAPIのage_group_countsを使用し、詳細の人数表示は§7-5に従う。画面上の候補切替とAPIの最大候補数を区別し、固定表示例をDBマスターの全件・上限とみなさない。
- **保存範囲**：詳細は§7-5、買い物リストは§7-9を参照する。公開JSON全体や全マスターの過去状態を再現できるとは扱わない。
- **要件・画面フロー**：要件定義v0.8 FR-013の旧しきい値・ポップアップの説明は、DB設計v1.7・画面設計v0.9および§8-5の1行表示と異なる。要件定義に残る旧ログイン先の記述も、現行の通常ログイン後`/items`と区別する。関連要件の記載整合と、保存済み献立の画面接続・表示範囲は別管理とする。
- **料金**：料金・利用上限は§8のDBマスターを正とする。ルートREADMEに残るライト100円／ファミリー200円の記載とは異なる。
- **セキュリティ・ログ**：認証境界は§1・7-8、機密情報の扱いはセキュリティ設計・ログ設計に従う。本番のログ収集基盤・保持期間・閲覧権限・監視条件を本書で確定しない。

### 11-3. 更新履歴

| バージョン | 更新日 | 主な仕様変更 |
| --- | --- | --- |
| v0.3.5 | 2026-11-23 | ひな形のquantity_type・nullable、登録経路とtemplate_idの入力・応答を定義 |
| v0.3.6 | 2026-12-01 | 在庫0・期限NULL、40分類、家族・苦手条件、内部通信・利用枠、写真・買い物リストを整理 |
| v0.3.7 | 2026-12-04 | 食事提案・詳細・調理確定・買い物リストの画面接続JSON、保存と計算の責務を定義 |
| v0.3.8 | 2026-12-06 | 用途タグ、表示snapshot、連続調理・再調理409、有料判定・写真予約、買い物リストの409優先と安全整数制約を反映 |
| v0.3.9 | 2026-12-12 | 調理時間上限・待ち時間、個の整数消費、料理別年齢人数、追加材料の表示、Redis世代管理、決済エラー、実Firebaseの公開鍵検証、試用期間のJST日付計算を反映。保存済み提案・人数履歴・代用範囲の未確定境界を整理 |
| v0.3.10 | 2026-12-13 | 自由入力の苦手食材の照合未対応と牛乳・豆乳の代用割当を既知の制約として明記。対応見送り・発表時の回避策・今後の検討範囲を区別 |
| v0.3.11 | 2026-12-16 | モデル向け主候補可否・Mastraでの主候補所属検証、料理ID選択とPythonによる対象者確定・同一代替ID集約・旧保存互換・複数種類の未対応境界を定義。不要な代替関係のモデル向け除外と、新規提案の量不明案内を簡潔化 |
| v0.3.12 | 2026-12-17 | 料理別年齢区分別人数のsnapshot v2保存・詳細返却と、v1／NULL互換を定義。保存済み献立GET・調理状態・照合用versionと履歴再現範囲を定義 |
| v0.3.13 | 2026-12-19 | Stripe解約・取消・契約同期と解約予約フラグ、残数1行表示、保存済み献立GETの現行契約を整理。アルファ米の代用制約と、期限種類NULL／estimatedの個別内部理由および共通公開502の未解決境界を明記 |

## 12. 関連資料

- [要件定義v0.8](要件定義.md)：業務ルール・MVP範囲。
- [画面設計v0.9](画面設計.md)：表示項目・操作フロー。
- [DB設計v1.7](DB設計.md)：型・制約・保存構造・マスター。
- [技術選定](技術選定.md)：採用技術・Agentの方式。
- [セキュリティ設計](セキュリティ設計.md)：認証・認可・家庭間分離・秘密情報保護。
- [ログ設計v0.7](ログ設計.md)：診断ログ・機密情報の非露出。
- [テスト設計書v1.3.1](テスト設計書.md)：API・画面・DBの結合検証の観点。
- [環境変数の設定](環境変数の設定.md)：接続・認証設定。
- [Backend README](../backend/README.md)：起動・seed・キャッシュ無効化の手順。
- [運用設計](運用設計.md)：変更・レビューの運用。
