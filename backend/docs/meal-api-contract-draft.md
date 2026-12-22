# Issue #20 食事提案API 接続ドラフト（レビュー反映版）

2026-11-29 / 基準main `4b57970`。**関係者未承認の接続案であり、公開API・DB・Agentの実装完了を示さない。**

正式なAPI設計書への反映は Issue #92（元の非公開開発記録） で管理する。このファイルは実装と一緒に検討するためのドラフトで、[API設計v0.3.5](../../docs/API設計.md)を上書きしない。

## 1. 確定事項（再確認しない）

- Issue #20（元の非公開開発記録）、API設計§7・DB設計v0.4を基準にする。#76・#85・#88はmain反映済み。#86（人数換算）・#90（DB検索）・#91（在庫期限NULL、Draft）は未マージ。
- 今日のごはんは最大3候補。今日の候補同士は別案で、在庫を候補間で累積減算しない。1候補の主・代替は合算する。3日分は最大9食全体で累積割当を検証する。
- `suggestion_id`は`meal_plan_items.id`、今日の1候補／3日分の1食を指す。`plan_id`だけで9食分を確定・減算しない。
- 家族の`member_id`は取得・更新・代替割当で共通使用し、既存IDを維持する。名前は食事提案に表示しない。
- 大人1.0、3歳〜小学生0.8、0〜2歳0.0。材料・調理水は`recipes.servings`分の登録量を対象人数へ換算する。小分類一致だけで照合し、在庫・水・IDをコードで検証する。
- 水の3日目安は乳幼児を含む実人数×3000mL×3日。調理水は内訳であり再加算しない。未知量を0にしない。
- 在庫不足でも計算できる場合は、確認後に0を下限として減算する。大袋は使用後残量を利用者が選ぶ。未知のg量だけを理由に、この既存の大袋操作まで一律禁止しない。
- 変更された在庫version・無効な提案は409で再確認する。詳細表示・完了処理で別々の割当へすり替えない。
- 「作った」は全更新在庫のversionと家庭単位の冪等キーを検証する。同じキー・同じ内容の確定済み再送は、現在庫versionや失効の再検査より先に初回結果を返す。
- 提案は月30／60／90回、日間上限なし、試用中も通常枠。事前予約し、正常な部分達成も1回、AI障害・形式不正は非算入。月間上限は429 `RECIPE_LIMIT_EXCEEDED`。

## 2. DB提供状況と情報の時点

「DB設計にある」と「mainのモデル・マイグレーションにある」を区別する。

| 情報 | mainの提供状況 | 本案での扱い |
| --- | --- | --- |
| レシピ・材料・タグ・直接代替・note・group_code | ORM・0004／0005あり | 登録値を表示。正式シード提供は別途 |
| 在庫・分類・内容量・version・人数係数マスター | ORM・マイグレーションあり | 計算の入力。古い値を現在値と呼ばない |
| 家族・苦手、提案・1食・対象者・割当、利用予約・調理記録 | 設計あり。mainのORM・マイグレーションは未提供 | 担当者の提供を待つ。仮モデルを作らない |
| 主対象者・材料別換算結果・未達理由・レシピ内容の履歴 | 現行設計だけで完全保存できるとは未確認 | 保存範囲をぱんさんへの既存相談に含め、回答待ち |
| 現在庫の減算プレビュー | 保存済み割当＋現在庫から計算 | 別の履歴テーブルを先回りして追加しない |

保存する最小項目は、1食ID・主／代替・対象者・対象量・在庫割当・version。詳細な材料の換算結果を保存するか、マスター固定運用／変更時失効で再計算条件を保証するかは回答待ち。**現在のマスターから再計算したものを、保存済みスナップショットと称さない。** 全レスポンスのJSON保存を必須とはしない。

現行`meal_plan_stock_uses`の設計は整数個数と在庫名・期限・単位・versionを持つが、材料別のg割当や全レシピ本文を保存する設計ではない。`meal_plans.cooking_water_ml`も整数。#86のDecimal端数を未合意の丸めで保存しない。

## 3. 型・必須・NULLの案（未承認、実装しない）

| 項目 | 接続案 |
| --- | --- |
| ID | DB数値IDの文字列。`R017`等のseed用codeとは別 |
| 対象人数`servings` | JSON数値。登録基準人数は別の`recipe_servings` |
| 材料の登録量・必要量・不足量 | 十進文字列またはnull。不明なら`unknown_reason`を併記 |
| 換算後調理水・水の集計 | 十進文字列またはnullを提案。既存API例の数値型から変わるため、えなさんとの確認事項。登録マスターの整数mLとは区別 |
| 在庫個数・version | 整数または、設計上許される場合のみnull。個数へ端数を押し込まない |
| `calculation_status` | `verified`／`unknown`。計算済みと在庫充足を混同しない |
| `note` | 必須キー・文字列またはnull。AIで創作しない |

`usage.counted`・`family_summary`・`reference_date`はMVP必須項目にしない。利用状況は#41と共通化し、表示に必要なものだけ追加する。新しい項目名・型・200の範囲は公開前に確認する。

### 主・代替に共通の文脈付き詳細 Dish 案

主・代替で同じ構造を使う。代替だけ材料・設備・注意書きが欠ける構造にしない。

```json
{
  "recipe_id": "901",
  "recipe_name": "説明用カレー",
  "recipe_servings": 2,
  "servings": 2,
  "member_ids": ["401", "402"],
  "cooking_minutes": 1,
  "can_be_main_meal": true,
  "cooking_method": "非加熱",
  "equipment": {"uses_fire": false, "uses_microwave": false, "uses_cooking_water": false},
  "no_fire": true,
  "no_cooking_water": true,
  "registered_cooking_water_ml": 0,
  "cooking_water_ml": "0",
  "nutrition_groups": ["protein", "vegetable"],
  "note": "そのまま食べられる商品に限ります",
  "ingredients": [
    {
      "ingredient_id": "1101", "name": "カレー", "from_stock": true,
      "category_minor_code": "retort_curry", "registered_amount": "200",
      "required_amount": "200", "shortage_amount": "0", "unit_code": "g",
      "calculation_status": "verified", "unknown_reason": null
    },
    {
      "ingredient_id": "1102", "name": "塩", "from_stock": false,
      "category_minor_code": null, "registered_amount": null,
      "required_amount": null, "shortage_amount": null, "unit_code": null,
      "calculation_status": "unknown", "unknown_reason": "AMOUNT_NOT_DEFINED"
    }
  ],
  "steps": [{"number": 1, "text": "商品の表示を確認し、取り分ける"}]
}
```

これは架空データ。主2.0＋代替0.8＝通常食2.8人分、実人数は乳幼児1人を含む4人とする。代替は同じDish構造で、`recipe_id: "902"`・`recipe_servings: 1`・`servings: 0.8`・`member_ids: ["403"]`、登録材料100g→必要80gとし、注意書き・手順・調理水も返す。

現行仮データの`from_stock=false`は家にある前提の調味料で、不足計算から除く方向が回答済み。全材料の情報は残す。調味料の量不明だけで在庫側の計算まで不明とせず、調味料以外への一般化はしない。

## 4. 3APIの修正版

### POST /v1/meal-suggestions

```json
{"max_results": 3}
```

最大3件は確定。省略時3・整数1〜3・明示的nullは422という細部は接続案。家庭ID・在庫・家族条件を公開本文で指定させない。

200正常応答のカード例（材料・手順の詳細は文脈付きGETで取得）。`stock_uses`は主・代替を合算し、同一在庫はまとめる。

```json
{
  "status": "success",
  "suggestions": [
    {
      "suggestion_id": "601", "recipe_id": "901", "recipe_name": "説明用カレー",
      "member_ids": ["401", "402"], "servings": 2, "cooking_minutes": 1,
      "reason": "期限が近いカレーを使えるため",
      "nutrition_groups": ["protein", "vegetable"], "no_fire": true, "no_cooking_water": true,
      "note": "そのまま食べられる商品に限ります",
      "stock_uses": [
        {"stock_id": "101", "stock_version": 1, "stock_name": "説明用カレー200g", "expires_on": "2026-12-10", "expiry_precision": "day", "quantity": 1, "unit_code": "bag", "calculation_status": "verified"},
        {"stock_id": "102", "stock_version": 3, "stock_name": "説明用豆缶80g", "expires_on": "2027-01-31", "expiry_precision": "month", "quantity": 1, "unit_code": "can", "calculation_status": "verified"}
      ],
      "additional_ingredients": [{"name": "塩", "quantity_text": null, "message": "家にある前提の調味料。分量は確認してください"}],
      "alternatives": [{"recipe_id": "902", "recipe_name": "説明用豆料理", "member_ids": ["403"], "servings": 0.8, "display_reason": "カレーが苦手な人はこちら", "cooking_minutes": 1, "no_fire": true, "no_cooking_water": true, "note": null}],
      "calculation_status": "verified", "shortages": []
    }
  ],
  "issues": [],
  "message": null
}
```

### POST /v1/meal-plans

```json
{"mode": "no_fire", "days": 3}
```

モードは既存の`normal`／`no_fire`／`no_cooking_water`。省略値の最終契約は未承認。次は**1食成立・8食未達の完全例**。未達を不足量0や「不足なし」にしない。

```json
{
  "status": "partial", "plan_id": "701", "mode": "no_fire", "requested_meals": 9, "planned_meals": 1,
  "meals": [
    {
      "day": 1, "meal": "breakfast", "suggestion_id": "602", "recipe_id": "901", "recipe_name": "説明用カレー",
      "member_ids": ["401", "402"], "servings": 2, "cooking_minutes": 1,
      "nutrition_groups": ["protein", "vegetable"], "no_fire": true, "no_cooking_water": true,
      "meal_cooking_water_ml": "0",
      "alternatives": [{"recipe_id": "902", "recipe_name": "説明用豆料理", "member_ids": ["403"], "servings": 0.8, "display_reason": "カレーが苦手な人はこちら"}],
      "calculation_status": "verified"
    }
  ],
  "stock_usage_totals": [
    {"stock_id": "101", "stock_name": "説明用カレー200g", "expires_on": "2026-12-10", "quantity": 1, "unit_code": "bag", "calculation_status": "verified"},
    {"stock_id": "102", "stock_name": "説明用豆缶80g", "expires_on": "2027-01-31", "quantity": 1, "unit_code": "can", "calculation_status": "verified"}
  ],
  "shortages": [],
  "shortage_calculation_status": "unknown",
  "unfilled_slots": [
    {"day": 1, "meal": "lunch", "reason_code": "INSUFFICIENT_STOCK", "message": "在庫内で成立する献立を組めませんでした"},
    {"day": 1, "meal": "dinner", "reason_code": "INSUFFICIENT_STOCK", "message": "在庫内で成立する献立を組めませんでした"},
    {"day": 2, "meal": "breakfast", "reason_code": "INSUFFICIENT_STOCK", "message": "在庫内で成立する献立を組めませんでした"},
    {"day": 2, "meal": "lunch", "reason_code": "INSUFFICIENT_STOCK", "message": "在庫内で成立する献立を組めませんでした"},
    {"day": 2, "meal": "dinner", "reason_code": "INSUFFICIENT_STOCK", "message": "在庫内で成立する献立を組めませんでした"},
    {"day": 3, "meal": "breakfast", "reason_code": "INSUFFICIENT_STOCK", "message": "在庫内で成立する献立を組めませんでした"},
    {"day": 3, "meal": "lunch", "reason_code": "INSUFFICIENT_STOCK", "message": "在庫内で成立する献立を組めませんでした"},
    {"day": 3, "meal": "dinner", "reason_code": "INSUFFICIENT_STOCK", "message": "在庫内で成立する献立を組めませんでした"}
  ],
  "water": {"reference_period_days": 3, "reference_required_ml": "36000", "cooking_required_ml": "0", "stock_available_ml": "20000", "reference_shortage_ml": "16000", "calculation_status": "verified", "unknown_stock_ids": []},
  "infant_supplies": {"infant_count": 1, "baby_food": {"stocks": [{"stock_id": "201", "stock_name": "説明用離乳食", "quantity": 6, "unit_code": "bag"}], "stock_meals": null, "shortage_meals": null, "calculation_status": "unknown", "message": "食数換算・不足の基準は未確定です"}, "formula": {"stocks": [{"stock_id": "202", "stock_name": "説明用液体ミルク", "quantity": 3, "unit_code": "bottle"}], "message": "必要量・使用方法は商品の表示を確認してください"}},
  "issues": [],
  "message": "1食まで組めました。残り8食の材料別不足量は未算出です"
}
```

- `planned_meals == len(meals)`、成立枠＋未達枠＝9。同じ枠を重複させない。
- `shortages: []`は特定済みの不足明細がないという意味で、未算出なら必須の`shortage_calculation_status: unknown`と未達理由を併記する。品目が判明して量だけ不明なら、明細にnullと理由を返す。画面は配列だけを見て「不足なし」としない。
- `stock_usage_totals`は成立食の集計。1食の減算には使わない。未達枠の料理や必要袋数を創作しない。
- `meal_cooking_water_ml`は主・代替を合算した1食分、`water.cooking_required_ml`は**成立した食だけ**の合計。未達8食も調理水0だとは解釈しない。水の3日目安36Lは1食成立でも変更しない。
- 容量不明なら`stock_available_ml`・`reference_shortage_ml`をnull、`calculation_status: unknown`と`unknown_stock_ids`で説明する。飲用だけの別必要量を推測せず、目安36L＋調理水という加算もしない。
- 乳幼児なしは`infant_supplies: null`。離乳食の3日9食・袋数→食数換算は未確定なので数値化しない。MVPは登録数・単位を表示する。

### GET /v1/recipes/{id}

- `suggestion_id`なしは登録マスターの詳細。`servings`・材料`amount`・`cooking_water_ml`は登録人数分。新しく生成・算入しない。
- 文脈付きは`GET /v1/recipes/901?suggestion_id=601`。最上位に現在のマスターを混在させず、**文脈の各料理は同じDish構造**にする案。主・代替とも換算後の調理水・材料・手順・設備・noteを返す。
- 主レシピIDと家庭所属を照合。代替IDで同じ文脈を取得できるかは今回増やさず、主レシピのURLで代替詳細も返す案をレビューする。
- 次の`main`・`alternatives[].dish`は§3のDishを配置するフィールド（表の型定義でありJSON例の省略記号ではない）。

| 文脈付き応答の必須キー | 型・意味 |
| --- | --- |
| `suggestion_id` | 数字文字列。保存済みの1食ID |
| `main` | Dish。対象量のメイン |
| `alternatives` | `{display_reason: string, dish: Dish}`の配列。なしは空配列 |
| `meal_cooking_water_ml` | 主・代替の換算後調理水合計、十進文字列／null |
| `stock_uses` | 保存済みの1食の割当。POST例と同じ構造 |
| `shortages` | 型別の不足明細配列 |
| `completion_preview` | 現在庫と保存済み要求量を比較した確認用情報。下記 |

`main`への整理は従来のフラット例と異なる新しい案なので、公開前にえなさん・ぱんさんに一括確認する。主と代替を別構造で維持するより実装を小さくする意図であり、既存の公開API実装を書き換えたものではない。

プレビュー例（1食ID601の主・代替をまとめて確認）。`quantity_before`と`current_version`は現在値、`requested_quantity`と`expected_stock_versions`は保存済み割当由来。

```json
{
  "status": "ready",
  "expected_stock_versions": [{"stock_id": "101", "version": 1}, {"stock_id": "102", "version": 3}],
  "stock_changes": [
    {"stock_id": "101", "current_version": 1, "requested_quantity": 1, "quantity_before": 1, "deduct_quantity": 1, "quantity_after": 0, "shortage_quantity": 0, "unit_code": "bag"},
    {"stock_id": "102", "current_version": 3, "requested_quantity": 1, "quantity_before": 2, "deduct_quantity": 1, "quantity_after": 1, "shortage_quantity": 0, "unit_code": "can"}
  ],
  "bulk_stock_ids": [],
  "issues": []
}
```

プレビューの`status`案は`ready`／`requires_review`。`ready`は要求量を計算でき、現在のversionが保存値と一致すること。既知の不足量がある場合も確認を経た0下限減算の既存方針を維持する。version不一致・対象在庫削除・数管理の換算不能では`requires_review`と理由を返す。詳細で履歴を表示できることと、減算できることは分ける。提案そのものが無効なら既存の409 `SUGGESTION_EXPIRED`。このプレビュー構造・詳細GETでの見せ方は未承認。

**プレビュー再取得で保存済み割当・expected_versionを勝手に現在値へ付け替えない。** 同じ在庫を使う次の食は、1食目の確定後に409になり得る。同じplanだからversion不一致を許可する実装はしない。連続確定の再確認動線は既存の保存・更新時の相談に加える具体論として、ぱんさんの回答を待つ。

## 5. 不足・状態・エラーをそろえる

| 型 | 不足量のキー | NULL時 |
| --- | --- | --- |
| `kind: stock` | `missing_quantity`: 整数／null、`unit_code`: 在庫単位 | `reason_code`・`message`を必須とする案 |
| `kind: ingredient` | `missing_amount`: 十進文字列／null、`unit_code`: 材料単位 | 同上。整数個数と同じキーに混在させない |
| `kind: recipe` | `missing_meals`: 整数／null | 料理名・食材を創作せず説明する |

提案応答は常に各APIの配列キー（`suggestions`または`meals`）、`issues`、`message`を持つ案。`success`は有効提案あり、3日分の`partial`は成立1〜8食、`not_found`は正常検索だが条件に合う候補なし。候補件数・枠数と矛盾させない。Tool／AIの不正応答・未計算量を`not_found`に置き換えない。`calculation_unknown`の公開HTTP・候補表示の可否は決定前なので、今回その応答スキーマを実装せず、未実装の分岐を正常な空結果にも落とさない。

| 状態 | 確定済み／今回の案 |
| --- | --- |
| 正常な候補なし・正常な部分達成 | 200の既存方針。部分達成は1回算入。0食・再送の算入は回答待ち |
| AI形式・ID・対象者の不正 | 正常0件と区別し非算入。`AI_OUTPUT_INVALID`の具体HTTPは回答待ち |
| AI・内部サービスの通信障害 | `AI_SERVICE_UNAVAILABLE`等の公開割当は回答待ち。内部通信エラーを空結果にしない |
| 認証・DB障害 | 既存の401／503 `AUTH_SERVICE_UNAVAILABLE`／安全な500を利用 |
| 提案・在庫・メンバーが他家庭 | 所属照合し404で存在を開示しない |
| 月間上限 | 確定済み429 `RECIPE_LIMIT_EXCEEDED` |
| 有効予約を含む枠不足・予約失効 | 正式コード・クライアント応答は回答待ち。`RECIPE_SLOT_BUSY`等を確定扱いにしない |

共有マスターのレシピGETに家庭初期化が必要かは未決定。公開時はFirebase認証必須。家族未設定・全員乳幼児の扱いも、未合意のエラーコードを追加しない。

「作った」へは既存の`suggestion_id`・`idempotency_key`・全更新在庫の`expected_stock_versions`・利用者選択の`bulk_remaining_updates`を渡す。画面計算の減算量を信頼しない。未成立枠や文脈なしマスター詳細から、架空の提案IDを作らない。

## 6. 最小限の確認リスト（送信していない）

相談済みの区分はIssue #20の記録基準。今回Discordへ再依頼・投稿していない。

| 相手 | 新規に確認する内容（まとめて1回のレビューを想定） | 既存の相談・課題として回答を待つもの |
| --- | --- | --- |
| えなさん | この修正版の詳細Dish・十進文字列・不足型・プレビューの表示契約。内部サービス配置・認証ヘッダー・環境設定を含む接続方法 | 未完成画面・内部通信を勝手に実装しない。利用状況は#41との共通化を待つ |
| ぱんさん | 本案の最小保存項目で詳細と減算が一致するか。同一planの連続確定時に再確認をどう行うか | 11/28相談済みの保存・有効期間・在庫／家族変更時・減算受け渡し。モデルや履歴設計を仮作成しない |
| ひとみさん | 家族未設定／通常食0人分（全員乳幼児）の場合に返す案内 | #32・#33の提供、食数換算等の既存未決定事項。member_id維持・人数係数・登録人数基準は再確認しない |

最終丸め・包装／大袋換算、not_found／再送の算入、予約・AI障害の公開HTTPは既存の未確定事項であり、今回のコードで決めない。マスター単体GETの家庭初期化要否・代替IDの文脈GET・再表示方法は、公開接続時に必要な範囲だけ確認する。履歴一覧などの新機能は追加しない。

## 7. 今回の実装と後続の機能単位

今回：FastAPI側の未接続JSON通信クライアントと、HTTPスタブ／モックのテスト。`main.py`・認証基盤・Compose・Node側サービス・DB・画面・公開APIは変更しない。認証方式・本番URL・timeout等の値は未設定で、呼出元に要求する。外部モデル・本物のMastraとの結合成功とは扱わない。

1. このドラフトと、通信・障害処理・テスト・backend READMEを同じ機能のPRにまとめる。小さな補助処理だけの追加PRを増やさない。
2. 内部接続方式・担当の了承後にNode側Mastra・#90接続を同じ機能に追加する。未マージ#90／#86を複製・先取りしない。
3. 保存基盤と契約がそろったら、今日のごはん＋文脈付き詳細＋完了APIへの受け渡しを1機能PRにする。
4. 3日分＋累積割当＋水・乳幼児在庫を次の機能PRにする。各PRにテスト・READMEを含め、正式API設計への反映は#92でまとめる。
