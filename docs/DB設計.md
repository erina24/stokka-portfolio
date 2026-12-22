# DB 設計

> この資料は、要件定義 v0.4・画面設計 v0.3・技術選定・API設計 v0.1 と、**11/15 のチームMTGの決定**をもとにしています。
> 11/15 に決まったものには【11/15 決定】、まだ決まっていないものには【未決定】と書いています。

- 担当:ぱん(API 設計のゆりと一緒に決める)/更新日:2026-12-19
- 項目の名前は、ゆりの **API設計 v0.1** の JSON の名前にそろえています(DB のカラム名=API の項目名にすると、変換がいらず、まちがいがへるため)
- バージョン履歴:
  - v0.1(2026-11-14):案(テーブル一覧・ER 図・各テーブルの項目・制約・相談すること)。ゆりの API設計 v0.1 に項目の名前・提案の保存・「作った」の二重減算の防ぎ方を合わせた
  - v0.2(2026-11-15):11/15 MTG の決定を反映(期限切れの判定・提案に出さない在庫・0個の在庫・冷蔵庫/冷凍庫・在庫が足りないとき・人数の換算・中身の量・レシピの4項目・プランと写真の回数・撮り放題の1週間)
  - v0.2.1(2026-11-15):11/15 夜の team-chat_a の決定を反映(家族の区分に0〜2歳・大分類「ミルク・離乳食(0〜2歳)」)。API設計 v0.2 に合わせて `recipes.water_ml` を `cooking_water_ml` に、家族を消したときの提案の扱いを足した。PR #13 ゆりの2点(提案したときの在庫の情報・「作った」の1回目の返事)を反映
  - v0.2.2(2026-11-16):「作った」の記録の在庫 ID を残す形に変更・小分類の初期データ27種類(お題の25+ミルク・離乳食の2。えなのたたき台)・0〜2歳の水・レシピの材料と在庫の合わせ方(ゆりの案)を反映
  - v0.2.3(2026-11-17):講師の指摘3つを反映(写真の回数の数え方・苦手な物のくらべ方・外部キーのインデックス)。PR #31 のレビューで、`content_amount` の CHECK(0 より大きい・numeric(8,2))を追加。11/16 夜の Discord の合意(ひとみ・えな・ゆり)に合わせた
  - v0.2.4(2026-11-18):11/18 の Discord の合意を反映(ファミリーにも上限・お試しは写真1日30回・回数のリセット・レシピ提案の回数・のこり回数のお知らせ・写真の予約の期限切れ)。PR #36 のえな・ゆりのコメント(確定時にも5分以内か確かめる・集計に `is_counted = true` を明記)を反映
  - v0.2.5(2026-11-19):11/18 夜のひとみの決定を反映(レシピ提案の回数 無料30・ライト60、お試しでもレシピはふつうの回数、のこり回数のお知らせの出し方としきい値・レシピのお知らせの列)。PR #31 のレビューで気づいた点(大袋のときは `unit_id` も NULL)を CHECK に足した。11/19 の Discord の決定(ID の型・`subcategory_source` をなくす・`meal_slots` は MVP で使わない・レシピ提案も処理の前に枠をとる)と、要件定義 v0.6(#47)・11/19 MTG(レトルトの小分類・お米の期限はこのあと)を反映
  - v0.3(2026-11-21・中間レビュー版):11/21 のひとみの分類の決定を反映(大分類のコードと名前・小分類 27 → 36 種類)。11/21 MTG(お米は「推奨される食べきり目安」・ガムなどは MVP の対象外)を反映し、`expiry_type` に `estimated`(目安)を足した。プランの「目安:1日1回」の書き方を直した(PR #55 ゆり・ひとみのコメント)。#62 のゆりの質問とえなの案(11/21)で、今の在庫の分類の移しかえ(決められない物は小分類を未設定)と、お米の目安は利用者が日付を入れる形にした。マイグレーション 0003 と同じ内容
  - v0.3.1(2026-11-28):レシピの表をマイグレーション 0004 で作った。`recipes.code` を足し、レシピの表の CHECK を書いた(#20 ゆりの食事提案のため)
  - v0.4(2026-11-28):11/30 までの追加をマイグレーション 0005 でまとめた。①大分類「冷蔵品」(卵・豆腐・納豆・乳製品)と小分類「冷凍野菜」(36 → 40 種類)②在庫が 0 のときは期限を入れなくてもよい(ゆり・えな)③買い物リストの保存(`shopping_lists`・`shopping_list_items`)と、仮の基準 v0.1 を持つ `stockpile_groups`・`age_groups`、小分類とグループの対応(`subcategories.stockpile_group_code`)④ `plans.monthly_price_yen`(月の値段)・`stripe_price_id` を UNIQUE に ⑤ `recipes.note`(レシピの注意書き)⑥苦手な物の候補のグループ(`food_tag_groups`・`food_tags.group_code`。`member_dislikes.group_code` は家族の表を作るときに足す)。PR #88 のゆりのレビューで、買い物リストの量を bigint に・わからない理由の列を足す・期限なしの在庫があると downgrade を止める・レシピの `code` と `id` の書き分け・Stripe の値段の変え方の書き分け・確認中の仕様の書き分けを直した
  - v0.5(2026-11-29):食事提案の保存・利用回数・「作った」の記録の表をマイグレーション 0006 で作った(`app_settings`・`photo_scans`・`suggestion_uses`・`usage_notices`・`meal_plans`・`meal_plan_items`・`meal_plan_alternatives`・`meal_plan_stock_uses`・`cook_logs`・`cook_log_items`)。`cook_logs.servings`(何人分作ったか)を足した。表の中で守れる決まり(状態と確定の日時・今日のごはんの順位か3日分の枠のどちらか1つ・数の足し算・足りないときの理由)を CHECK にした。`meal_plan_alternative_members` は家族の表(`family_members`)を作るときに足す。1か月の回数の上限は今までどおり `plans` に持つ(11/30 の講義で変わっても UPDATE だけ)
  - v0.5.1(2026-11-29):ひとみの提案で、野菜ジュースの買い物リストのグループを `ready_to_eat` から `side_dish`(副菜)に変えた(マイグレーション 0007。UPDATE だけ)。ひな形に「おすすめ」の印 `item_templates.is_recommended` を足した(0008)
  - v0.5.2(2026-11-29):PR #95 のゆりのレビュー3点を直した。①3日分で組めなかった枠と理由を残す表 `meal_plan_unfilled_slots` を足した(0006)②提案が消えても1回目の `suggestion_id` を返せるように、`cook_logs.suggestion_id`(外部キーにしない)を足した(0006)③候補が0件(`not_found`)のときは回数に数えず、予約を解放する(ゆり 11/29・PR #95)。ひとみの相談(初めに入れるデータの入れ方 #33・#42)の②で、ひな形を見分けるコード `item_templates.code`(UNIQUE)を足した(0009)
  - v0.6(2026-11-29):ひとみの依頼(家族の条件 #32)で、家族の表をマイグレーション 0010 で作った(`family_members`・`member_dislikes`・`meal_plan_alternative_members`)。v0.4・v0.5 で「家族の表を作るときに足す」としていた `member_dislikes.group_code` と代わりを食べる人の表もここで作った。ひとみの家族の API(PR #99)の決まりに合わせて、呼び名・苦手な物の名前は空白だけにしない・味付けは `tag_code` が必ず入る・グループは食材だけ、を CHECK にした
  - v0.7(2026-11-30):ひとみの相談で、体調別の目じるし(FR-015)を在庫に自由な「#タグ」を付ける形にし、タグの表をマイグレーション 0011 で作った(`stock_tags`・`stock_item_tags`)。一度使ったタグは候補に出す・在庫一覧でタグでしぼる。食事提案と期限の表示はタグを見ない
  - v0.8(2026-12-02):マイグレーション 0012 でまとめて直した。① Stripe の通知を受けとった記録 `stripe_webhook_events`(通知 ID を UNIQUE にして、同じ通知を2回処理しない。11/30 決定)② レシピの作り方 `cooking_method` に `電子レンジ` を足した(ひとみ #118)③ お試しの日数 `app_settings.trial_days` を 7 → 14 日(要件定義 v0.8・ゆり #84)④ 買い物リストの在庫がわからない理由を1グループに複数持てるように `shopping_list_items.stock_unknown_reasons`(配列)にし、小分類が入っていない在庫を残す表 `shopping_list_unclassified_stocks` を足した(ゆり #84 ②・#123 のコメント)。⑤ ライトの月の値段 `plans.monthly_price_yen` を 100 → 300 円(ひとみ #123)。PR #112 のレビューで見つかった古い書き方(4-4 の苦手な物の API 名・お試しの「1週間」)も直した
  - v0.9(2026-12-05):マイグレーション 0013 で、ファミリーの月の値段 `plans.monthly_price_yen` を 200 → 500 円にした(ひとみのお願い)。`stripe_price_id` は seed で入れる(ひとみ担当)
  - v1.0(2026-12-05):マイグレーション 0014 で、備蓄のめやすのグループ `stockpile_groups` の `water` の名前を「水」→「水・飲み物」にした(モック v1.0・画面設計 UI-018 に合わせた。#73)。コードと数え方(`drinking_water` だけを数える)は変えない
  - v1.1(2026-12-05):ゆりの #138 の相談で、マイグレーション 0015 で2つ足した。① `meal_plan_items.calculation_snapshot`(jsonb):提案したときの計算の写し(主料理の対象者・追加材料・不足の情報・1食ごとの調理水量など)。画面に出すだけ ② `meal_plan_stock_uses.expected_stock_version`:「作った」でくらべる在庫の version。3日分で前の食事を作ったら、同じ計画のまだ作っていない食事の分だけ進める(1食目を作ると2食目が 409 になるのを防ぐ)
  - v1.2(2026-12-05):用途タグの有料の範囲が決まった(ひとみ・ゆり・ぱん、Discord 12/5)。**タグを付ける・外すのだけ有料**で、付いているタグを見る・しぼりこむのは無料でもできる(お試しが終わっても、付けたタグは見える)。タグの数の上限を「1つの在庫に5つ・1家庭50こ」に決めた(#160 の API で確かめる)。表は変えない
  - v1.3(2026-12-06):ゆりの #138 がマージされたので、「同じ1食をもう一度『作った』にできるか」を決まったことへ移した。**できない**(もう一度作るときは新しく提案する)。API で `cook_logs` を見て 409 `SUGGESTION_ALREADY_COOKED` にする。`cook_logs` に UNIQUE(`household_id`, `suggestion_id`)は入れない。表は変えない
  - v1.4(2026-12-08・12-10 追記):最近の決まりに合わせて文を直した(表は変えない)。① ほかの家庭のデータは 403 ではなく、ないのと同じ 404 で隠す(API設計 v0.3.8・セキュリティ設計)② 大袋の「なくなった」(`empty`)は新規の登録でも API が受け付ける。画面は新規では出さない(12/7 MTG・#193)③ `full` の表示名は「未開封・たっぷり」(#193)④ 缶・本・パック・個は整数で使う(#184)⑤ 調理時間の上限でレシピをしぼる(#183)と、`cooking_time_minutes` の CHECK(10/20/30)を書いた ⑥ 3日分の人数の表示は、写しの家族 ID から数える(#195)⑦「まだ決まっていないこと」のうち、決まったものを「決まったこと」へ移した。12/10 に、12/9 までにマージされた PR も足した:⑧ レシピ検索キャッシュの世代 `app_settings.recipe_master_generation`(#187)⑨ 今日のごはんも年齢区分別の人数を返す(#210)・レシピ詳細の人数は写しの家族 ID を今の家族で数える(#208)⑩ アルファ米をもどす時間は調理時間に入れない(#190)⑪ お試しの写真の回数は `app_settings` の値を API から画面に出す(#164)
  - v1.5(2026-12-14):最近の決まりに合わせて文を直した(表は変えない)。① お試しは登録した日の翌日から14日間・最後の日の 23:59(日本時間)まで(#212・API設計 §8-2)② `recipe_alternatives.dislike_tag_code` が null の代わりの関係は、食事提案では使わない(#223・API設計 §7-2)③ 袋・食も整数に切り上げて使う(#224)④ 牛乳・豆乳、アルファ米は同じ小分類の中で代用の割り当てが起きることがある(既知の制約。#227・12/13 ゆりの相談)⑤ 古い「お試しの1週間」と、決まっていた買い物リストの【チームで確認中】を直した
  - v1.6(2026-12-16):最近の PR に合わせて文を直した。① `households.cancel_at_period_end`(解約の予約)を書いた(マイグレーション 0016・ひとみの #251・#40)② 新しい提案では、同じ代わりのレシピは1行にまとめ、人数を足す(ゆりの #241)。表は ① の1列だけ(0016 で入っている)
  - v1.7(2026-12-17):のこり回数のお知らせを、いまの画面の作りに合わせて直した(ひとみの #41・#256)。写真で登録はいつも「のこり〇回」、今日のごはん・災害時のメニューはのこりが少ないときだけ。ポップアップ(`usage_notices` を使う形)は今後の改善にした。表は変えない
  - v1.8(2026-12-19):最近の PR に合わせて文を直した(表は変えない)。① `households.cancel_at_period_end` を入れる API に、契約の同期(`POST /v1/billing/subscription/sync`)を足した(ゆりの #266・API設計 v0.3.13)② 保存した献立の人数は、写し(`calculation_snapshot`)の `schema_version` 2 に、提案したときの年齢区分別の人数を入れる形になった(ゆりの #263)。「まだ決まっていないこと」から「決まったこと」へ移した

---

## 1. 設計方針

- **DBMS**:PostgreSQL【11/15 決定】
- **命名**:テーブルは英語の複数形・snake_case(例:`stock_items`)。カラムも snake_case
- **主キー**:`id bigint`(`GENERATED ALWAYS AS IDENTITY`)。外部キーは `〇〇_id`
  - API で返すときは**文字列**にする(例 `"101"`。API設計 1-3)【v0.2.5 11/19 決定⑧】
- **日時**:`timestamptz`(`created_at`・`updated_at` はすべてのテーブルに付ける。下の表では省略)
- **選択肢の値**:PostgreSQL の enum 型は使わず、`varchar` +`CHECK` 制約にする(あとから選択肢を足しやすい)
  - 画面に出す選択肢で、あとから増えそうな物(大分類・小分類・単位・保管場所)は**マスターテーブル**にする
- **家庭ごとのデータ**:家庭のデータを持つテーブルには、かならず `household_id` を持たせる。API はトークンから家庭 ID を出し、`WHERE household_id = ?` でしぼる。**ほかの家庭のデータは、ない物と同じ 404 で返し、あるかどうかを知らせない**(API設計 v0.3.8 §1・セキュリティ設計)【v1.4】。403 は有料機能が使えないとき(`PAID_FEATURE_REQUIRED`)など、隠す必要のない権限エラーだけに使う
- **削除**:MVP は**物理削除**(行を消す)。家庭を消したら、その家庭のデータもいっしょに消す(`ON DELETE CASCADE`)
- **写真は保存しない**(要件 FR-003)。写真用のテーブル・カラムは作らない
- **計算はプログラムで**:在庫の減らし方・3日分の在庫や水の合計は、AI ではなく FastAPI 側で計算する(技術選定 4章)
- **ORM・マイグレーション**:SQLAlchemy +Alembic【11/16 決定】。初期データ(大分類・単位・保管場所・ひな形・レシピ・プラン・年齢区分)は seed スクリプトで入れる
- **あとから変える数字は DB に置く**:写真の回数(プランごと)・人数の換算は、コードに直接書かずマスターテーブルに置く(11/15 決定「回数は1か所で管理し、あとから変えられるように」)

## 2. ER 図

```mermaid
erDiagram
  plans ||--o{ households : "プラン"
  households ||--o{ photo_scans : "写真の読み取り回数"
  households ||--o{ suggestion_uses : "レシピ提案の回数"
  households ||--o{ usage_notices : "のこり回数のお知らせ"
  households ||--o{ users : "ログインする人"
  age_groups ||--o{ family_members : "年齢区分"
  households ||--o{ family_members : "家族"
  family_members ||--o{ member_dislikes : "苦手な物"
  households ||--o{ stock_items : "在庫"
  categories ||--o{ subcategories : ""
  categories ||--o{ stock_items : "大分類"
  subcategories |o--o{ stock_items : "小分類"
  units |o--o{ stock_items : ""
  storage_locations |o--o{ stock_items : "保管場所"
  item_templates |o--o{ stock_items : "ひな形から"
  households ||--o{ stock_tags : "#タグ"
  stock_items ||--o{ stock_item_tags : ""
  stock_tags ||--o{ stock_item_tags : "付いている在庫"
  categories ||--o{ item_templates : ""
  recipes ||--o{ recipe_ingredients : "材料"
  recipes ||--o{ recipe_tags : "タグ"
  food_tags ||--o{ recipe_tags : ""
  food_tag_groups |o--o{ food_tags : "グループ"
  food_tag_groups |o--o{ member_dislikes : "どのグループで入れたか"
  food_tags |o--o{ member_dislikes : "選んだときだけ"
  recipes ||--o{ recipe_alternatives : "代わりのレシピ"
  categories |o--o{ recipe_ingredients : ""
  subcategories |o--o{ recipe_ingredients : ""
  households ||--o{ meal_plans : "提案の保存"
  meal_plans ||--o{ meal_plan_items : "1食ずつ(suggestion_id)"
  recipes ||--o{ meal_plan_items : ""
  meal_plan_items ||--o{ meal_plan_alternatives : "苦手な人の代わり"
  meal_plan_alternatives ||--o{ meal_plan_alternative_members : ""
  family_members ||--o{ meal_plan_alternative_members : ""
  meal_plan_items ||--o{ meal_plan_stock_uses : "使う在庫"
  stock_items |o--o{ meal_plan_stock_uses : ""
  households ||--o{ shopping_lists : "買い物リスト"
  shopping_lists ||--o{ shopping_list_items : "グループごと"
  stockpile_groups ||--o{ shopping_list_items : ""
  shopping_lists ||--o{ shopping_list_unclassified_stocks : "分類の確認"
  stock_items ||--o{ shopping_list_unclassified_stocks : ""
  stockpile_groups |o--o{ subcategories : "備蓄のめやす"
  households ||--o{ cook_logs : "作った"
  meal_plan_items |o--o{ cook_logs : ""
  cook_logs ||--o{ cook_log_items : "減らした在庫"
  stock_items |o--o{ cook_log_items : ""
```

> テンプレートには draw.io の案がありますが、画面設計と同じく GitHub でそのまま見られる mermaid にしました。

## 3. テーブル一覧

| まとまり | テーブル | 内容 | 家庭ごと |
| --- | --- | --- | --- |
| 家庭・ログイン | `households` | 家庭(アカウント)・調理時間・プラン・お試し | ○ |
| | `users` | Firebase のユーザーと家庭のつながり | ○ |
| | `photo_scans` | 写真を読み取った記録(回数を数える) | ○ |
| | `suggestion_uses` | レシピ提案の記録(回数を数える)【v0.2.4】 | ○ |
| | `usage_notices` | のこり回数のお知らせを出した記録(月に1回だけ出す)【v0.2.4】 | ○ |
| 家族の条件 | `family_members` | 家族1人ずつ(区分・呼び名) | ○ |
| | `member_dislikes` | 1人ずつの苦手な食材・味付け | ○(親経由) |
| 在庫 | `stock_items` | 在庫(期限ちがいは別の行) | ○ |
| | `stock_tags` | 家庭ごとの #タグ(体調不良・キャンプ など。一度使ったら候補に出す)【v0.7】 | ○ |
| | `stock_item_tags` | 在庫とタグのつながり【v0.7】 | ○(親経由) |
| マスター | `categories` | 大分類(主食・魚・肉…) | |
| | `subcategories` | 小分類(ごはん・めん・パン…) | |
| | `units` | 単位(缶・袋・個…) | |
| | `storage_locations` | 保管場所(キッチン・パントリー…) | |
| | `item_templates` | ひな形リスト(よくある食品) | |
| | `plans` | プラン(無料・ライト・ファミリー)と写真・レシピ提案の回数 | |
| | `app_settings` | お試しの日数・1日の回数・予約の分数など、あとから変える数字【v0.2.4】 | |
| | `age_groups` | 年齢区分と人数の換算 | |
| | `stockpile_groups` | 備蓄のめやすのグループ(水・主食・主菜・副菜・そのまま)と1人1日の量【v0.4】 | |
| レシピ | `recipes` | レシピ(ひとみが用意) | |
| | `recipe_ingredients` | レシピの材料(食材分類で書く) | |
| | `food_tags` | 食べ物のタグ(苦手な物の候補とレシピのタグで共通。マスター)【v0.2.3】 | |
| | `food_tag_groups` | 苦手な物の候補のグループ(野菜・きのこ/魚・肉 など)【v0.4】 | |
| | `recipe_tags` | レシピのタグ(カレー・デザート など) | |
| | `recipe_alternatives` | 代わりのレシピ | |
| 提案 | `meal_plans` | 提案のまとまり(今日のごはん/3日分) | ○ |
| | `meal_plan_items` | 1食ずつ・候補ずつの中身(= `suggestion_id`) | ○(親経由) |
| | `meal_plan_alternatives` | 苦手な人の代わりのメニュー | ○(親経由) |
| | `meal_plan_alternative_members` | 代わりを食べる人(名前は出さない) | ○(親経由) |
| | `meal_plan_stock_uses` | 1食で使う在庫の割り当て | ○(親経由) |
| | `meal_plan_unfilled_slots` | 3日分で組めなかった枠と理由(API の `unfilled_slots`)【v0.5.2】 | ○(親経由) |
| 作った | `cook_logs` | 「作った」の記録 | ○ |
| | `cook_log_items` | そのとき減らした在庫と数 | ○(親経由) |
| 決済 | `stripe_webhook_events` | Stripe の通知を受けとった記録(同じ通知を2回処理しない)【v0.8】 | |
| 買い物リスト | `shopping_lists` | 買い物リストの計算の結果(家庭・日数ごとに最新の1つ)【v0.4】 | ○ |
| | `shopping_list_items` | グループごとの必要な量・在庫・足りない量【v0.4】 | ○(親経由) |
| | `shopping_list_unclassified_stocks` | 分類の確認が必要な在庫(小分類が入っていない)【v0.8】 | ○(親経由) |

## 4. テーブル定義

> 型の `varchar(n)` の n は、画面設計の入力チェックに合わせています。

### 4-1. households(家庭)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| cooking_time_minutes | smallint | YES | | 調理時間の上限(10/20/30 分)。NULL=まだ家族の条件を入れていない(API `cooking_time_minutes`)。`CHECK (cooking_time_minutes IS NULL OR cooking_time_minutes IN (10, 20, 30))`【v1.4 で CHECK を書いた。0001 から入っている】 |
| plan_code | varchar(20) | NO | 'free' | いまのプラン `plans.code`(`free`/`light`/`family`)【11/15 決定】 |
| trial_started_at | timestamptz | NO | now() | お試し(2週間。写真は1日30回まで)の元になる日時 = 登録した日時。お試しは**登録した日の翌日から**数える(登録した日はおまけ)【11/15 決定・11/18 変更・v0.8 で2週間・v1.5 #212】 |
| trial_notice_shown_at | timestamptz | YES | | お試しのポップアップを出した日時。NULL=まだ出していない(1回だけ出す)【11/15 決定】 |
| stripe_customer_id | varchar(255) | YES | | Stripe の顧客 ID |
| stripe_subscription_id | varchar(255) | YES | | Stripe の月払いの契約 ID |
| current_period_end | timestamptz | YES | | 有料プランが使える最後の日時。解約しても、この日時までは使える【11/15 決定】 |
| cancel_at_period_end | boolean | NO | false | 解約を予約しているか。true=今の期間の終わり(`current_period_end`)で有料プランが終わる。解約しても `current_period_end` までは有料のまま。値は決済の API(Stripe の通知・支払い後の確認・契約の同期 `POST /v1/billing/subscription/sync`・解約の取り消し)が入れ、無料にもどるときは false にする。画面で解約の予定を出すのに使う【v1.6 0016・#251・#40】。Stripe 側で解約を予約した日時(`cancel_at`)だけが来たときも true にする【v1.8 #266】 |

- 無料プランはカード登録なしで使う(Stripe の ID は NULL のまま)。有料は月払いのみ・自動更新(年払いは WANT)【11/15 決定】
- **お試しの期間**【v1.5 #212・API設計 §8-2】:登録した日(日本時間)はおまけで、**翌日から `trial_days`(14)日間、最後の日の 23:59:59(日本時間)まで**。お試し中かは `trial_started_at <= 今 <= 終わりの日時` で計算する(保存しない)。例:12/11 20:00 に登録 → 12/25 23:59:59 まで
  - のこりの日数(画面の帯「あと3日」)は「最後の日 − 今日」(日本時間の日付の差)。最後の日は 0
  - `trial_days` が 0 のときは、お試しなし
- お試しの表示は「お試し期間は写真を1日30回まで使えます」【11/18 決定】
- Stripe の項目の細かいところは、決済の担当(ひとみ)が実装するときに足し引きしてよい
- 1つの家庭に1つのアカウントを家族で使う(要件 FR-001)。将来、家族それぞれのアカウントにするときは `users` を増やすだけでよい形にしている
- 「家族の条件は入っている?」(画面設計 3章・API `family_setup_complete`)は、`family_members` が1人以上いて `cooking_time_minutes` が入っているかで判定する案
- **調理時間でレシピをしぼる**【v1.4 #183】:食事提案では `recipes.cook_minutes <= households.cooking_time_minutes` のレシピだけを候補にする(保存前のチェックと同じ `<=`)。`cooking_time_minutes` が NULL のときはしぼらない。DB の変更はない
- 調理時間の選択肢(10/20/30)を増やすときは、上の CHECK を変えるマイグレーションがいる(12/7 MTG で 12/10 以降に検討。下の「まだ決まっていないこと」)

### 4-2. users(ログインする人)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| firebase_uid | varchar(128) | NO | | Firebase Authentication のユーザー ID(UNIQUE) |
| household_id | bigint | NO | | `households.id` |
| email | varchar(255) | YES | | 表示用。正しい値は Firebase 側にある |

- **パスワードは持たない**(Firebase が管理する)。テンプレートの `password` カラムは消す
- 初めてログインしたとき(API `POST /v1/me/bootstrap`)、`firebase_uid` が無ければ `households` と `users` を**1つのトランザクションで**作る。`firebase_uid` の UNIQUE があるので、同じ人が2回送っても家庭は増えない(API C-04)

### 4-2b. photo_scans(写真の読み取り回数)【v0.2.3 講師の指摘①を反映・v0.2.4 11/18 の合意を反映・v0.5 で表を作った】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| household_id | bigint | NO | | `households.id` |
| scanned_at | timestamptz | NO | now() | 読み取りを始めた日時(=予約した日時。この日時の月・日=日本時間で数える) |
| status | varchar(10) | NO | 'reserved' | `reserved`(処理中の枠)/`completed`(入力候補が出た=確定)【v0.2.3】 |
| is_counted | boolean | NO | true | 月の回数に数えるか。**お試しの2週間のときだけ `false`**(お試しは月の回数ではなく、1日30回で数える)。ファミリーも `true`【v0.2.4 変更】 |
| completed_at | timestamptz | YES | | 確定した日時【v0.2.3】 |

- `CHECK (status IN ('reserved','completed'))`
- `CHECK ((status = 'completed') = (completed_at IS NOT NULL))`(確定した行だけ確定の日時がある)【v0.5】
- **写真そのものは保存しない**。「読み取った」という記録だけ残す
- **1回と数えるのは、入力候補が出たときだけ**。読み取れなかった(`unreadable`)・AI のエラーは0回(11/16 ひとみ・えな合意)。表裏2枚をまとめて送っても1回(11/18 えな)
- 使い切っても手入力では登録できる(11/15 決定)

**回数の数え方**【v0.2.4 11/18 ひとみ・えな・ゆり合意】

| 回数 | 数え方 | くらべる上限 | もどる時 |
| --- | --- | --- | --- |
| 今月の回数 | その家庭の、今月(日本時間)の、`is_counted = true` かつ `status = 'completed'` の行の数 | `plans.monthly_photo_limit`(無料5・ライト30・ファミリー100) | 日本時間の毎月1日 |
| お試しの今日の回数 | その家庭の、今日(日本時間)の、`is_counted = false` かつ `status = 'completed'` の行の数 | `app_settings.trial_daily_photo_limit`(30) | 日本時間の0時 |

- **のこり回数** = いまのプランの上限 − その月に数えた回数(0より小さければ0)。日割りはしない
  - 月のとちゅうでプランを変えても、その月に数えた回数はそのまま使う(例:無料で5回使ったあとライトにしたら 30−5=のこり25回)
  - 解約して無料にもどった月に、もう5回以上使っていたら、のこり0回(手入力はできる)
- お試しの2週間は月の回数に数えない(`is_counted = false`)ので、お試しが終わった月も上限を全部使える
- 記録はお試しでも残す。お試しが終わった日に、いきなり上限をこえないようにするため(講師の指摘)
- お試しで30回に届いたら、画面に「今日の写真は使い切りました。明日また使えます。手入力はできます」と出す(のこり回数のお知らせは出さない)

**同時に送られても上限をこえない流れ**(11/16 えなの案・ゆり賛成。数を数えるのは DB、Redis は使わない)

1. 読み取りの前に、`households` の行を `SELECT ... FOR UPDATE` で短い時間だけロックする
2. お試し中かどうかで、上の表の「今月の回数」か「お試しの今日の回数」を数える(**`is_counted` の条件を必ず入れる**)。あわせて、処理中の枠(同じ `is_counted` の `reserved` で、始めてから5分以内の物)を数える
   - 使った回数が上限以上 → 429 `PHOTO_LIMIT_EXCEEDED`(行は足さない)
   - 使った回数+処理中の枠が上限以上 → 429 `PHOTO_SLOT_BUSY`(「読み取り中です。少し待ってからもう一度お試しください」)
   - 空きがある → `status = 'reserved'` の行を1行足して(=1枠確保。お試し中は `is_counted = false`)、コミットしてロックを外す
3. ロックを外してから AI で読み取る
4. 入力候補が出た → **予約がまだ5分以内のときだけ**、その行を `status = 'completed'`・`completed_at = now()` にする(=1回として確定)
   - `UPDATE photo_scans SET status = 'completed', completed_at = now() WHERE id = ? AND household_id = ? AND status = 'reserved' AND scanned_at > now() - interval '5 minutes'`
   - 1行も変わらなかった(5分をこえた・行が消えていた)→ 確定せず、回数も数えない。API は 409 `PHOTO_RESERVATION_EXPIRED`(「読み取りの有効期限が切れました。もう一度お試しください」)。もう一度のときは、手順1から新しく予約する【v0.2.4 11/18 えな・ゆり合意】
5. `unreadable`・AI のエラー → その行を消す(=枠を戻す)
6. 途中で止まった枠:`reserved` のまま5分たった行は、手順2で数えず、手順4でも確定できない(=自動で戻る)。残った行は、あとでまとめて消してよい
- **お試しもファミリーも、ほかのプランと同じように枠をとる**(11/18 からファミリーにも上限がつき、お試しも1日30回になったため)【v0.2.4 変更】
- 5分は AI の待ち時間(1商品 5〜23 秒)より長くした案。`app_settings.photo_reservation_minutes` で1か所に持つ
- **月のまたぎ**:どの月の1回かは `scanned_at`(読み取りを始めた日時)の月(日本時間)で決める(API #34 の確認事項)。お試しの「今日」も同じく `scanned_at` の日で決める
- **確定は1回だけ**:手順4の `UPDATE` は `reserved` の行だけを確定するので、同じ読み取りが2回確定されることはない。また5分をこえた枠は確定できないので、その枠をほかの読み取りが使ったあとに古い処理が確定して上限をこえる、ということも起きない(PR #36 えなの指摘)

### 4-2c. suggestion_uses(レシピ提案の回数)【v0.2.4 追加・v0.2.5 枠をとる形に変更・v0.5 で表を作った】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| household_id | bigint | NO | | `households.id` |
| kind | varchar(20) | NO | | `today`(今日のごはん)/`three_days`(3日分)。`meal_plans.kind` と同じ値 |
| used_at | timestamptz | NO | now() | 提案を始めた日時(=予約した日時。この日時の月=日本時間で数える) |
| status | varchar(10) | NO | 'reserved' | `reserved`(処理中の枠)/`completed`(提案を返せた=確定)【v0.2.5】 |
| completed_at | timestamptz | YES | | 確定した日時【v0.2.5】 |

- `CHECK (kind IN ('today','three_days'))`・`CHECK (status IN ('reserved','completed'))`・`CHECK ((status = 'completed') = (completed_at IS NOT NULL))`【v0.5】
- **作り直し**も、提案を出すたびに1回(ファミリーの月90回は「1日3回やり直しても足りる回数」)。**候補が0件(`not_found`)のときは数えない**(利用者は提案を受け取れていないため。予約の行は消して枠を戻す)【v0.5.2 11/29 ゆり(PR #95)】
- **1回と数えるのは、提案をちゃんと返せたときだけ**。「今日のごはん」も「3日分」も、提案1回につき1回(3日分は料理の数ではなく、まとめて1回)。在庫が足りず**7食までしか組めなかったとき(`partial`)も1回**。AI のエラーや、形がそろわなかったときは数えない(11/18 ゆり・えな、11/19 ゆり 19:17)
- `meal_plans` は家庭・`kind`・`mode` ごとに最新の1つだけ残す(4-13)ので、回数はそこからは数えられない。だから別のテーブルにする
- **今月の回数** = その家庭の、今月(日本時間)の、`status = 'completed'` の行の数。`plans.monthly_recipe_limit`(無料30・ライト60・ファミリー90)とくらべる。**1日の上限はない**。もどるのは日本時間の毎月1日。のこり回数・プラン変更のときの考え方は写真と同じ
- お試しの2週間でもレシピ提案はふつうのプランの回数で数える(お試しで多くなるのは写真だけ)【v0.2.5 11/18 夜 ひとみ決定】

**同時に送られても上限をこえない流れ**(写真と同じ形)【v0.2.5 11/19 決定⑩・要件定義 v0.6】

1. 提案の前に、`households` の行を `SELECT ... FOR UPDATE` で短い時間だけロックする
2. 今月の `completed` の数と、処理中の枠(`reserved` で、始めてから `app_settings.recipe_reservation_minutes` 分以内の物)を数える
   - 使った回数が上限以上 → 429 `RECIPE_LIMIT_EXCEEDED`(行は足さない)
   - 使った回数+処理中の枠が上限以上 → 429(処理中。コードはゆりの API設計 #34 で決める。写真にそろえるなら `RECIPE_SLOT_BUSY`)
   - 空きがある → `status = 'reserved'` の行を1行足して、コミットしてロックを外す
3. ロックを外してから AI で提案を作る
4. 提案を返せた(`partial` もふくむ)→ 予約がまだ有効なときだけ `status = 'completed'`・`completed_at = now()` にする(写真の手順4と同じ `UPDATE`。切れていたら確定しない)
5. AI のエラー・形がそろわなかった → その行を消す(=枠を戻す)
6. 途中で止まった枠は、時間がたてば数えなくなる(写真と同じ)

### 4-2d. usage_notices(のこり回数のポップアップ)【v0.2.4 追加・v0.2.5 変更・v0.5 で表を作った】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| household_id | bigint | NO | | `households.id` |
| kind | varchar(20) | NO | | `photo`(写真)/`recipe`(レシピ提案) |
| year_month | char(7) | NO | | どの月のお知らせか(日本時間。例 `2026-11`) |
| remaining | smallint | NO | | ポップアップを出したときののこり回数(3 か 1) |
| shown_at | timestamptz | NO | now() | 出した日時 |

- `CHECK (kind IN ('photo','recipe'))`・`CHECK (year_month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$')`・`CHECK (remaining >= 0)`【v0.5】
- UNIQUE(`household_id`, `kind`, `year_month`, `remaining`)(**同じ月・同じ回数のポップアップは1回だけ**)

**いまの画面の出し方**【v1.7 12/16 決定・#41・#256】

| 画面 | 出し方 |
| --- | --- |
| 写真で登録 | 見出しの下に、いつも1行出す。お試し中は「お試し期間中｜今日のこり〇回」、お試しのあとは「今月のこり〇回」(12/9 の決まり) |
| 今日のごはん・災害時のメニュー | のこりが上限の10分の1以下になったら「今月のこり〇回」を1行出す(無料 月30回 → のこり3回から/ライト 月60回 → のこり6回から)。お試し中も出す(お試し中もレシピは月の回数に数えるため) |
| 0 回 | いまのエラーの文のまま(写真「写真の読み取りの回数を使い切りました。手入力で登録できます」/レシピ「今月のレシピの提案の回数を使い切りました」) |

- のこり回数は `GET /v1/billing/usage` の `remaining` から、画面で毎回決める(保存しない)。写真を読み取ったあと・提案を探したあとに読み直す
- `usage_notices`・`plans.photo_notice_thresholds`・`plans.recipe_notice_thresholds`・`app_settings.notice_popup_max_remaining` は、いまは使わない(表と列は残す)
- 下の「ポップアップ」の出し方(v0.2.5)は、**今後の改善**にした(作っていない)

**のこり回数のお知らせの出し方**(写真・レシピ共通)【v0.2.5 11/18 夜 ひとみ決定】 → **今後の改善**(v1.7 で、いまの画面には入れないことにした)

| のこり回数 | 出し方 | 記録 |
| --- | --- | --- |
| 20・10・5 回(プランのしきい値にあるとき) | ポップアップにせず、写真・提案のボタンの近くに小さく「のこり○回」 | 保存しない(のこり回数から毎回計算する) |
| 3・1 回 | ポップアップで知らせる(それぞれ月に1回だけ) | `usage_notices` に1行足す。もう行があれば出さない |
| 0 回 | 「今月は使い切りました。手入力はできます」+プランの案内 | 保存しない |

- どの回数で出すかは、プランごとに `plans.photo_notice_thresholds`・`plans.recipe_notice_thresholds` に持つ(4-10b)。しきい値のうち `app_settings.notice_popup_max_remaining`(3)以下はポップアップ、それより上は小さく表示
- たくさん使う人ほどポップアップが多くならないように、ポップアップは3回・1回だけにした(ひとみ)
- お試しの2週間は、写真ののこり回数のお知らせを出さない(お試しで30回に届いたときの文は 4-2b)。レシピはお試しでもふつうに出す
- ふだんは回数を画面に出さず、プラン選択の画面に「今月の利用(写真 ○/100回 など)」をまとめて出す。これは `photo_scans`・`suggestion_uses` から計算する(保存しない)。API はゆりの #34、画面はひとみの #41

### 4-3. family_members(家族1人ずつ)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| household_id | bigint | NO | | `households.id` |
| age_group | varchar(20) | NO | | `age_groups.code`:`adult`(大人)/`elementary`(小学生)/`preschool`(未就学児・3歳以上)/`infant`(0〜2歳) |
| nickname | varchar(10) | YES | | 呼び名。画面で見分けるためだけに使い、**食事提案には出さない** |
| sort_order | smallint | NO | 0 | 画面での並び |

> v0.6 で表を作った(0010)。`household_id` は `ON DELETE CASCADE`、`age_group` は `ON DELETE RESTRICT`(使われている区分は消せない)。`CHECK (nickname IS NULL OR btrim(nickname) <> '')`(空白だけの呼び名は API で NULL にする。#99)

- 1家庭 1〜10人(数のチェックは API で行う)
- 家族の保存は全員まとめて送る(PUT /v1/family。#99)。`member_id`(= `id`)がある人は更新、ない人は新しく足し、送られなかった人は消す。消した人の苦手な物・前の提案の代わりの割り当ても消える(CASCADE)
- 人数は行の数で数える(「人数」カラムは持たない)
- 何人分かは、`age_groups.portion` を足して出す(例:大人2人+子ども2人 = 1.0×2+0.8×2 = 3.6人分)【11/15 決定】

### 4-4. member_dislikes(苦手な物)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| family_member_id | bigint | NO | | `family_members.id`(`ON DELETE CASCADE`) |
| kind | varchar(20) | NO | | `ingredient`(食材)/`flavor`(味付け。からい・すっぱい・にがい など)。API では `dislikes[].kind` に同じ値を入れる(`PUT /v1/family`・#99)【v0.8 で API 名を直した】 |
| name | varchar(20) | NO | | 苦手な物の名前(画面に出す文字。自由入力のときは入れた文字のまま) |
| tag_code | varchar(30) | YES | | `food_tags.code`。**候補から本人が選んだときだけ**入る。選ばなかった・候補が出なかったときは NULL【v0.2.3】 |
| group_code | varchar(30) | YES | | `food_tag_groups.code`。自由入力を**どのグループの「+ ここに追加」から入れたか**。グループの外の自由入力は NULL(AI に「セロリ(野菜)」のように渡せる)。候補から選んだときは `food_tags.group_code` を入れる(#99)【v0.4 #32 追加の相談・v0.6 で作った】 |

> v0.6 で表を作った(0010)。`tag_code`・`group_code` は `ON DELETE RESTRICT`。CHECK:`kind IN ('ingredient', 'flavor')`/`btrim(name) <> ''`/`group_code IS NULL OR kind = 'ingredient'`(グループは食材だけ)/`kind = 'ingredient' OR tag_code IS NOT NULL`(味付けは候補から選ぶだけなので `tag_code` が必ず入る。#99)

- 苦手な物は**家族1人ずつ、必要な人だけ**(要件 FR-007)。1人50個まで(数のチェックは API。#99)
- 候補から選んだときは、名前とグループは `food_tags` の物を入れる(#99 の整え方)。タグの種類(`food_tags.kind`)と `kind` が同じかは API で確かめる(表をまたぐので CHECK にはできない)
- 同じ物(種類と名前が同じ)が2つ送られたら、API が1つにまとめてから保存する(候補から選んだ方を残す。#99)
- **アレルギーのカラムは作らない**(MVP は入力なし・注意文を表示)
- UNIQUE(`family_member_id`, `kind`, `name`)
- **くらべ方**【v0.2.3 講師の指摘②を反映・11/16 ひとみ・えな合意】:苦手な物とレシピは、**`tag_code` どうし(コード)だけ**で自動でくらべる。文字(`name`)どうしではくらべない(「カレー」と「カレーライス」がずれるため)
  - 入力した文字から近い候補を出して(例:「カレーライス」→「カレー」)、本人が選んだときだけ `tag_code` を入れる(候補を出すしくみ=えな、家族の条件の画面と保存=ひとみ)
  - `tag_code` が NULL の苦手な物は、自動ではずす対象にしない。献立の参考(AI に渡す材料)にだけ使う

### 4-5. stock_items(在庫)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| household_id | bigint | NO | | `households.id` |
| name | varchar(50) | NO | | 商品名(必須) |
| category_id | bigint | NO | | 大分類 `categories.id`(必須) |
| category_major_custom | varchar(20) | YES | | 大分類が「そのほか」(`other`)で手入力したときの文字。それ以外は NULL |
| subcategory_id | bigint | YES | | 小分類 `subcategories.id`。AI が入れて利用者が確認 |
| quantity_type | varchar(10) | NO | | `count`(数で管理)/`bulk`(大袋) |
| quantity | integer | YES | | 個数。`count` のとき必須。0〜999 |
| unit_id | bigint | YES | | 単位 `units.id`。`count` のとき必須 |
| remaining_level | varchar(10) | YES | | 大袋の残量。`full`(未開封・たっぷり)/`half`(半分)/`low`(少し)/`empty`(なくなった)。`bulk` のとき必須。画面の表示名は `frontend/lib/stock/options.ts`【v1.4 #193 で full の表示名を変えた。値は変えない】 |
| content_amount | numeric(8,2) | YES | | 1つあたりの中身の量(例:水 2000、ツナ缶 70)。**入れなくてもよい**【11/15 決定】。入れるときは 0 より大きい数(`CHECK (content_amount IS NULL OR content_amount > 0)`。小数は2けたまで・最大 999999.99)【v0.2.3】 |
| content_unit | varchar(10) | YES | | 中身の量の単位 `g`/`ml`【11/15 決定】 |
| expires_on | date | YES | | 期限。年・月だけのときは**その月の最後の日**を入れる。**数量が 0・大袋が「なくなった」のときだけ NULL にできる**(それ以外は必須)【v0.4】 |
| expiry_precision | varchar(10) | YES | 'day' | `day`(日まで)/`month`(年・月だけ)。表示を「2027年7月15日」か「2027年7月」かに分ける。`expires_on` が NULL のときは NULL【v0.4】 |
| expiry_type | varchar(20) | YES | 'best_before' | `best_before`(賞味期限)/`use_by`(消費期限)/`estimated`(目安。お米など)【v0.3】。必須ではない |
| storage_location_id | bigint | YES | | 保管場所 `storage_locations.id`。NULL=在庫一覧に「未登録」 |
| item_template_id | bigint | YES | | ひな形から登録したとき `item_templates.id`(`ON DELETE SET NULL`) |
| input_method | varchar(10) | NO | 'manual' | `manual`(手入力)/`template`(ひな形)/`photo`(写真)。あとで使われ方を見るため |
| version | integer | NO | 1 | 直すたびに1ふえる。同時に直したときの上書きを防ぐ(API `version`・409) |

**ルール**
- **必須は4つ**:商品名・数量(大袋は残量)・期限・大分類(11/12 決定)。ただし期限は、在庫が 0 のときだけ入れなくてもよい(下)【v0.4】
- **在庫が 0 のときの期限**【v0.4 11/28 ゆり・えな】:数量 0(大袋は「なくなった」)で登録するときは、`expires_on`・`expiry_precision`・`expiry_type` を NULL にできる(買い物リストのために「持っていない物」を登録するため)。数量が 1 以上・大袋が「たっぷり・半分・少し」のときは期限が必須。**数量が 0 になっても、入っている期限は消さない**
  ```sql
  CHECK ((expires_on IS NULL) = (expiry_precision IS NULL))            -- 日付と精度は2つセット
  CHECK (expiry_type IS NULL OR expires_on IS NOT NULL)                 -- 日付がないのに種類だけは入れない
  CHECK (expires_on IS NOT NULL
         OR COALESCE(quantity = 0, false)
         OR COALESCE(remaining_level = 'empty', false))                 -- 期限を空にできるのは在庫が 0 のときだけ
  ```
  - `quantity`・`remaining_level` は片方がかならず NULL なので `COALESCE` する(NULL のままだと CHECK が通ってしまう)
  - `expiry_precision`・`expiry_type` には DB のデフォルトがある。SQLAlchemy で NULL を入れるときは `None` ではなく `null()` を使う(`None` だと INSERT から外れてデフォルトが入る。今の `expiry_type` と同じ)
  - 期限なしの 0 個に数を入れる(買ってきた)ときは、期限もいっしょに入れる(入れないと CHECK で止まる)
  - 在庫一覧の「期限が近い順」(`ORDER BY expires_on`)では、期限なしはいちばん下に来る(PostgreSQL は昇順で NULL が最後)
- **同じ商品でも期限がちがえば別の行**(要件 FR-005)。商品名に UNIQUE は付けない
- **中身の量と単位は2つセット**:`CHECK ((content_amount IS NULL) = (content_unit IS NULL))`・`CHECK (content_unit IS NULL OR content_unit IN ('g','ml'))`(PR #31 のスキーマと同じ。ひな形も同じ)【v0.2.5】
- 小分類を AI が入れたか利用者が直したか(`subcategory_source`)は持たない(MVP ではいらない。11/19 えな)【v0.2.5 11/19 決定⑨】
- **数量はマイナスにしない**:`CHECK (quantity IS NULL OR quantity BETWEEN 0 AND 999)`
- **数で管理と大袋のどちらか一方だけ**:
  ```sql
  CHECK (
    (quantity_type = 'count' AND quantity IS NOT NULL AND unit_id IS NOT NULL AND remaining_level IS NULL)
    OR
    (quantity_type = 'bulk' AND remaining_level IS NOT NULL AND quantity IS NULL AND unit_id IS NULL)
  )
  ```
- **大袋の「なくなった」(`empty`)**【v1.4】:DB は4つとも入れられる。API も新規の登録(POST)で `empty` を受け付け、そのときは期限の3項目を NULL にできる(API設計 §3・要件 FR-002・#91)。ただし**画面は新規の登録では「なくなった」を出さない**(12/7 MTG・#193)。修正の画面と「作った」のあとでは選べる
- **目安の期限**【v0.3 11/21 MTG・#62 えな・ゆり】:精米時期だけわかるお米などは、画面で「精米から約1か月」と案内し、**利用者が目安の日付を入力・確認して** `expires_on` に入れ、`expiry_type = 'estimated'` にする。精米年月しかわからなくても、日付を勝手に補わない。精米日からの自動計算は MVP のあと。画面では「推奨される食べきり目安」と出す。`CHECK (expiry_type IS NULL OR expiry_type IN ('best_before','use_by','estimated'))`。API の入力チェックの `estimated` は、ゆりが #62 のあとに別の PR で足す
- 期限のバッジ(期限切れ/1か月以内)は**保存しない**。表示するときに `expires_on` と今日の日付(日本時間)から計算する
- 「そのほか」の手入力:`category_major_custom` は、大分類が `other` のときだけ入れる(`CHECK (category_major_custom IS NULL OR 大分類が other)` は API でチェック)
- API では ID ではなく `category_major_code`・`category_minor_code`・`unit_code`・`storage_location_code` の **code** でやりとりする。DB は ID で持ち、API でマスターの `code` に変える
- 大袋の残量を「数」で持たず4段階にしたのは、画面が4段階の選択だから。レシピの使用量(g など)とは合わせず、使ったあとに利用者が選び直す(要件 FR-010)。「半分」から残りの g を計算しない(API 3-1 と同じ)
- 中身の量(`content_amount`)が入っていない在庫は、水や g の計算を「わからない(unknown)」にする。0 として計算しない(API 3-1)

### 4-5b. stock_tags(在庫の #タグ)【v0.7 11/30 ひとみの相談・0011 で作った】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| household_id | bigint | NO | | `households.id`(`ON DELETE CASCADE`) |
| name | varchar(20) | NO | | タグの名前。**「#」は付けずに入れる**(画面で「#体調不良」のように付けて出す) |

> CHECK:`name <> '' AND name = btrim(name)`(空・前後の空白はだめ。API で前後の空白を取ってから入れる)/`left(name, 1) NOT IN ('#', '＃')`。UNIQUE(`household_id`, `name`)

- 体調別の目じるし(要件 FR-015)を、決まった選択肢ではなく、**家庭ごとの自由なタグ**にした(例 #体調不良 #子どもの風邪用 #キャンプ)
- 在庫の登録・編集でタグを付ける。**一度使ったタグは候補に出す**(= その家庭の `stock_tags` の行)
- 在庫を消しても、タグは候補として残る。使っていないタグを消す・名前を変える画面は、MVP では作らない(必要になったら API で `DELETE` すれば、付いていた在庫からもはずれる)
- 1つの在庫に付けられるのは**5つまで**、1家庭のタグは**50こまで**(API で確かめる。同時に登録しても50をこえないように、API は家庭の行をロックしてから数える)【v1.2 決定】
- 全角・半角のそろえ方(例「キャンプ」と「ｷｬﾝﾌﾟ」)は API で NFKC にそろえてから入れる案(DB は入ってきた文字のままくらべる)

### 4-5c. stock_item_tags(在庫とタグのつながり)【v0.7・0011 で作った】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| stock_item_id | bigint | NO | | `stock_items.id`(`ON DELETE CASCADE`) |
| tag_id | bigint | NO | | `stock_tags.id`(`ON DELETE CASCADE`) |

> 主キー(`stock_item_id`, `tag_id`)(同じ在庫に同じタグは1つだけ)。INDEX(`tag_id`)

- 在庫一覧でタグを押したら、そのタグが付いた在庫だけにしぼる:
  ```sql
  SELECT s.* FROM stock_items s
  JOIN stock_item_tags t ON t.stock_item_id = s.id
  WHERE s.household_id = :hid AND t.tag_id = :tag_id;
  ```
- 在庫とタグが**同じ家庭か**は API で確かめる(表をまたぐので CHECK にはできない。タグは `household_id` でしぼって取り出す)
- タグを付けかえたら、在庫の `version` を1ふやす(同時に直したときの上書きを防ぐ。API)
- **食事提案と期限の表示はタグを見ない**(タグで提案からはずさない。11/30 ひとみの案)
- **有料なのは、タグを付ける・外すことだけ**。付いているタグを見る・しぼりこむのは無料でもできる(お試しが終わっても、付けたタグは見える。買い物リストの「見るのは無料・作るのは有料」とそろえた)。有料かどうかは API で #124 の共通の判定を見る(表は変えない)【v1.2 決定】

### 4-6. categories(大分類・マスター)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| code | varchar(20) | NO | | プログラム用の名前(UNIQUE。例:`staple`) |
| name | varchar(20) | NO | | 画面の名前 |
| sort_order | smallint | NO | 0 | 画面での並び |

初期データ(11/12 決定・**v0.3 で 11/21 ひとみの決定に変更**):

| code | name | v0.2.5 から |
| --- | --- | --- |
| staple | 主食 | |
| fish | 魚 | |
| meat | 肉 | |
| vegetable | 野菜 | |
| retort | レトルト・ルゥ | `sauce`(ソース)から変更。並びは5番目 |
| soup | スープ・汁物 | `side_dish`(おかず)から変更。並びは6番目 |
| fruit | 果物 | |
| drinks | 水・飲み物 | `water`(水)から変更 |
| chilled | 冷蔵品 | **新【v0.4】**(卵・豆腐・納豆・乳製品。ひとみの要望) |
| baby | ミルク・離乳食(0〜2歳)【11/15 夜 決定】 | |
| other | そのほか(手入力は `stock_items.category_major_custom`) | |

- 大分類は意味が変わったので、コードも変えた(sauce → retort、side_dish → soup、water → drinks)。今ある行のコードを書きかえるので、入っている在庫とのつながりは切れない(マイグレーション 0003)

### 4-7. subcategories(小分類・マスター)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| category_id | bigint | NO | | `categories.id` |
| code | varchar(30) | NO | | プログラム用の名前(UNIQUE) |
| name | varchar(30) | NO | | 画面の名前(例:ごはん・めん・パン・魚の缶詰) |
| sort_order | smallint | NO | 0 | |
| stockpile_group_code | varchar(20) | YES | | 買い物リストで数えるグループ `stockpile_groups.code`。NULL=どこにも数えない【v0.4】 |

- AI は**この一覧の中から**小分類を選ぶ(一覧にない物は作らせない)。返ってきた値が一覧にあるかはプログラムで確かめる
- 中身は**40種類**【v0.4】(v0.3 の36種類に、冷凍野菜・卵・豆腐・納豆・乳製品の4つを足した)。v0.3 は**36種類**【11/21 ひとみの決定】。v0.2.5 までは、お題 v1.1・v1.2 の25種類+ミルク・離乳食の2種類=27種類【11/16 決定】
- 一覧のたたき台はえな、DB設計への反映と管理はぱん(11/16 合意)。11/21 の分類はひとみが決め、英語のコードはぱんが付けた
- 名前だけ変わった・分けた物は、今の行のコードを書きかえる。新しい物は行を足す(マイグレーション 0003)
- **今の在庫の移しかえ**【#62 ゆり・えな 11/21】:新しい小分類のどれか決められない在庫は、自動で決めずに**小分類を未設定(NULL)**にして、利用者に選び直してもらう。大分類は残す。`version` は1ふやす
  - 「魚の缶詰」(`canned_fish`)の在庫 → 大分類は魚のまま、小分類は未設定(油漬・味付け・水煮のどれかわからないため。全部を油漬にはしない)
  - 「レトルト」(`retort_meals`)の在庫 → 大分類をレトルト・ルゥにして、小分類は未設定(カレー・丼の具・おかずのどれかわからないため)
  - 「肉の缶詰」(`canned_meat`)の在庫 → 「肉の缶詰・加工品」にそのまま入る(意味が広がっただけ)

初期データ(v0.4。いちばん右は買い物リストのグループ `stockpile_group_code`):

| 大分類 | 小分類 name | code | v0.2.5 からの変更 | グループ【v0.4】 |
| --- | --- | --- | --- | --- |
| 主食 staple | パックご飯 | packaged_rice | | `staple` |
| 主食 staple | アルファ米 | alpha_rice | | `staple` |
| 主食 staple | 携帯おにぎり | portable_onigiri | | `staple` |
| 主食 staple | 米 | rice | | `staple` |
| 主食 staple | 非常用パン・乾パン | emergency_bread | クラッカーもここ | `staple` |
| 主食 staple | おかゆ | rice_porridge | | `staple` |
| 主食 staple | 乾麺 | dried_noodles | | `staple` |
| 主食 staple | 粉・もち | flour_and_mochi | | `staple` |
| 主食 staple | インスタント麺 | instant_noodles | 新(カップ麺・袋麺) | `staple` |
| 主食 staple | シリアル・オートミール | cereal_and_oatmeal | 新 | `staple` |
| 主食 staple | 冷凍・チルドの主食 | frozen_staples | 新 | `staple` |
| 魚 fish | 魚の缶詰(油漬) | canned_fish_in_oil | `canned_fish` の行のコードを変更(今の在庫は小分類を未設定に) | `main_dish` |
| 魚 fish | 魚の缶詰(味付け) | canned_fish_seasoned | 新 | `main_dish` |
| 魚 fish | 魚の缶詰(水煮) | canned_fish_in_water | 新 | `main_dish` |
| 肉 meat | 肉の缶詰・加工品 | canned_and_processed_meat | `canned_meat` から変更 | `main_dish` |
| 肉 meat | 冷凍の肉のおかず | frozen_meat_dishes | 新 | `main_dish` |
| 野菜 vegetable | 豆の缶詰 | canned_beans | | `side_dish` |
| 野菜 vegetable | 野菜の缶詰 | canned_vegetables | | `side_dish` |
| 野菜 vegetable | 野菜ジュース | vegetable_juice | | `side_dish`(野菜をとる備えとして副菜に数える。0007・11/29 ひとみ) |
| 野菜 vegetable | 常温野菜 | shelf_stable_vegetables | | `side_dish` |
| 野菜 vegetable | 冷凍野菜 | frozen_vegetables | **新【v0.4】** | `side_dish` |
| レトルト・ルゥ retort | レトルトカレー・ハヤシ・シチュー | retort_curry | `retort_meals`(おかず)の行のコードを変更・移動(今の在庫は小分類を未設定に) | `main_dish` |
| レトルト・ルゥ retort | レトルト丼の具 | retort_donburi | 新 | `main_dish` |
| レトルト・ルゥ retort | レトルトおかず | retort_side_dishes | 新 | `main_dish` |
| レトルト・ルゥ retort | パスタソース | pasta_sauce | | — |
| レトルト・ルゥ retort | ルゥ | roux | | — |
| スープ・汁物 soup | スープ・みそ汁 | soup_and_miso_soup | | `side_dish` |
| 果物 fruit | 果物の缶詰 | canned_fruit | | `ready_to_eat` |
| 水・飲み物 drinks | 水 | drinking_water | | `water` |
| 水・飲み物 drinks | お茶・飲み物 | tea_and_drinks | 新 | — |
| 冷蔵品 chilled | 卵 | eggs | **新【v0.4】** | `main_dish` |
| 冷蔵品 chilled | 豆腐・納豆 | tofu_and_natto | **新【v0.4】** | `side_dish` |
| 冷蔵品 chilled | 乳製品 | dairy_products | **新【v0.4】**(牛乳・ヨーグルト・チーズ) | `ready_to_eat` |
| ミルク・離乳食 baby | ミルク | infant_formula | | — |
| ミルク・離乳食 baby | 離乳食 | baby_food | | — |
| そのほか other | 乾物 | dried_foods | | `side_dish` |
| そのほか other | ロングライフ牛乳・豆乳 | long_life_milk_and_soy_milk | | `ready_to_eat` |
| そのほか other | 栄養補助食品 | nutrition_supplements | | `ready_to_eat` |
| そのほか other | ふりかけ | furikake | | — |
| そのほか other | お菓子 | snacks | | `ready_to_eat` |

- **冷蔵品・冷凍野菜**【v0.4】:冷蔵庫・冷凍庫の物も在庫に入れられるようにした(ひとみの要望。まとめて1回で足した)。ロングライフ牛乳・豆乳(常温)は今までどおり「そのほか」。保管場所は冷蔵庫(`fridge`)・冷凍庫(`freezer`)を選べる(任意)
- **グループ(買い物リスト)**【v0.4・案】:1つの小分類は1つのグループだけに入る(二重に数えない)。ルゥ・パスタソース・ふりかけは1食にならないので入れない。ミルク・離乳食は 4-10c のとおり在庫の数だけ出すので入れない。対応を変えるときは `UPDATE subcategories SET stockpile_group_code = ...` だけでよい
- **お茶・飲み物(`tea_and_drinks`)は、水のめやす(1人1日3L)には入れない**。水のまとめに数えるのは `drinking_water` だけ(4-10c)
- ガムなど、ごはんにならない物は MVP の対象外(11/21 MTG)。入れたいときは「そのほか」+手入力

- 豆の缶詰は「野菜」、乾物・ふりかけは「そのほか」に入れる。主食・たんぱく源・野菜のマークはレシピ側で持つので、豆の缶詰もレシピではたんぱく源として扱える(ゆり)
- 大分類「そのほか」の小分類と、手入力(`category_major_custom`)はいっしょに使える。例:そのほか+乾物/そのほか+手入力「非常食セット」(小分類なし)
- ミルクは個数(本・個)、離乳食は食数(食)で登録する
- 分類を足すときは、Discord で提案 → 担当が決める → seed(一覧表)に書いて PR(11/12 合意)
- **同じ小分類の中での代用**【v1.5 既知の制約】:食事提案の在庫の割り当ては、小分類・期限・単位でえらび、商品名や原材料まではくらべない。だから同じ小分類の中で、意図しない代用の割り当てが起きることがある
  - ロングライフ牛乳・豆乳(`long_life_milk_and_soy_milk`):同じ小分類なので、豆乳を使う料理に牛乳の在庫が割り当てられることがある(API設計 §7-2・#227)
  - アルファ米(`alpha_rice`):白米・五目ご飯・わかめご飯など、種類や味付けの異なるアルファ米を同じ小分類で管理しているため、意図しない代用割当が起きることがある(12/13 ゆりの相談・#246)
  - 今は小分類を分けない(表は変えない)。分けるかは下の「まだ決まっていないこと」

### 4-8. units(単位・マスター)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| code | varchar(20) | NO | | UNIQUE(例:`can`) |
| name | varchar(10) | NO | | 缶/袋/個/本/パック/食 など |
| sort_order | smallint | NO | 0 | |

### 4-9. storage_locations(保管場所・マスター)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| code | varchar(20) | NO | | UNIQUE(例:`pantry`。API `storage_location_code`) |
| name | varchar(20) | NO | | キッチン/パントリー/押し入れ/玄関/**冷蔵庫/冷凍庫**/その他 |
| sort_order | smallint | NO | 0 | |

- MVP はみんな同じ選択肢(家庭ごとに増やせない)
- **冷蔵庫(`fridge`)・冷凍庫(`freezer`)を足す**。保管場所の登録は任意のまま【11/15 決定】
- 3日分の画面の「停電したら…」の案内文は画面に出す文なので、DB には持たない

### 4-10. item_templates(ひな形リスト・マスター)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| code | varchar(50) | YES | | ひな形を見分けるコード。UNIQUE。**seed スクリプトはこのコードで同じ行を上書きする**(名前は変わることがあるため。id は変えないので、在庫の `item_template_id` もずれない)。seed で入れる行には必ず入れる。NULL 可にしたのは、ほかのブランチのテストなどで code なしのひな形を作っても壊れないようにするため【v0.5.2・0009 ひとみの相談②】 |
| name | varchar(50) | NO | | 例:パックごはん・さば缶 |
| category_id | bigint | NO | | 大分類 |
| subcategory_id | bigint | YES | | 小分類 |
| quantity_type | varchar(10) | NO | 'count' | 選んだときに入る管理のしかた |
| content_amount | numeric(8,2) | YES | | 1つあたりの中身の量。**ひな形には最初から入れておく**(選ぶと在庫に入る)【11/15 決定】。在庫と同じく `CHECK (content_amount IS NULL OR content_amount > 0)`【v0.2.3】 |
| content_unit | varchar(10) | YES | | `g`/`ml`【11/15 決定】 |
| unit_id | bigint | YES | | 選んだときに入る単位 |
| is_recommended | boolean | NO | false | 「おすすめ」の印。在庫0で登録する画面で、最初から ✓ を付けておく(11/29 ひとみの相談①)。どれをおすすめにするかは、ひとみが #33 のデータで入れる(いまは18品の案)【v0.5.1・0008】 |
| sort_order | smallint | NO | 0 | |

- 選ぶと商品名・分類・単位が入るだけ。**自動で在庫にはしない**(要件 FR-004)
- ひな形の中身(どの食品を入れるか・中身の量)は、ひとみが用意する【11/15 決定】

### 4-10b. plans(プラン・マスター)【11/15 決定・v0.2.4 11/18 変更】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| code | varchar(20) | NO | | 主キー。`free`/`light`/`family` |
| name | varchar(20) | NO | | 無料/ライト/ファミリー |
| monthly_photo_limit | integer | NO | | 1か月の写真の読み取り回数。11/18 からファミリーにも上限がつくので NOT NULL にした【v0.2.4】 |
| monthly_recipe_limit | integer | NO | | 1か月のレシピ提案の回数(無料30・ライト60・ファミリー90)【v0.2.5 で NOT NULL に】 |
| photo_notice_thresholds | smallint[] | NO | '{}' | 写真ののこり回数のお知らせを出す回数(大きい順)【v0.2.4】 |
| recipe_notice_thresholds | smallint[] | NO | '{}' | レシピ提案ののこり回数のお知らせを出す回数(大きい順)【v0.2.5 追加】 |
| monthly_price_yen | integer | NO | 0 | 画面に出す月の値段(円)。無料0・**ライト300**・**ファミリー500**(ライトは 11/30 MTG の「有料300円」に合わせて v0.8 で 100 → 300。ファミリーは v0.9 で 200 → 500)。`CHECK (monthly_price_yen >= 0)`【v0.4】 |
| stripe_price_id | varchar(255) | YES | | Stripe の月払いの値段の ID(`price_...`。無料は NULL)。UNIQUE【v0.4】 |
| sort_order | smallint | NO | 0 | |

初期データ(11/18 夜の値。**あとから変えるときはこの表だけ直す**):

| code | name | monthly_photo_limit | monthly_recipe_limit | photo_notice_thresholds | recipe_notice_thresholds |
| --- | --- | --- | --- | --- | --- |
| free | 無料 | 5 | 30(目安:1日1回) | {3,1} | {10,5,3,1} |
| light | ライト | 30 | 60(目安:1日2回) | {10,5,3,1} | {20,10,5,3,1} |
| family | ファミリー | 100 | 90(目安:1日3回) | {20,10,5,3,1} | {20,10,5,3,1} |

- ファミリーの月90回は「1日3回やり直しても足りる回数」(ひとみ)
- 上限をつける理由は、講座の API の利用ガイド「短い時間にたくさんのリクエストを送らない」を守るためと、使いすぎ(いたずらなど)をふせぐため。費用が理由ではない(11/18 ひとみ)
- 回数はコードに直接書かない(11/15 決定)
- **値段の差しかえ**【v0.4】:Stripe の値段(Price)はあとから金額を変えられないので、値段を変えるときは Stripe で新しい値段を作り、この表の2つを直すだけにする(コードは変えない)
  ```sql
  UPDATE plans SET monthly_price_yen = 150, stripe_price_id = 'price_xxx' WHERE code = 'light';
  ```
- **新しく申し込む人と、今契約している人で分けて考える**【v0.4 PR #88 ゆり】
  - 新しく申し込む人の値段を変える:上の UPDATE だけ。これから申し込む人は新しい `stripe_price_id` で契約する
  - 今契約している人の値段を変える:`plans` を直しても、Stripe の契約(Subscription)は古い値段のまま。変えるときは Stripe 側で契約の値段を移す作業が別にいる(やり方・お知らせの仕方は、決まったときに Stripe の担当と決める)
  - そのため `plans.monthly_price_yen` は「いま申し込むときの値段」。今の契約の値段は Stripe の契約を見る
- `stripe_price_id` はテストモードと本番で値がちがうので、マイグレーションには入れない(NULL のまま。テストモードの ID が決まったら、上の UPDATE で入れる)

### 4-10d. app_settings(あとから変える数字・マスター)【v0.2.4 追加・v0.5 で表を作った】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| key | varchar(50) | NO | | 主キー |
| value | integer | NO | | 値 |
| note | varchar(100) | YES | | 説明 |

初期データ:

| key | value | note |
| --- | --- | --- |
| trial_days | 14 | お試しの日数(登録した日の翌日から。登録した日はおまけ)。0 以上で入れる。0 はお試しなし。v0.8 で 7 → 14(要件定義 v0.8)・v1.5 で数え方を #212 に合わせた |
| trial_daily_photo_limit | 30 | お試し中の写真の1日の回数 |
| photo_reservation_minutes | 5 | 写真の予約(処理中の枠)が有効な分数 |
| recipe_reservation_minutes | 5 | レシピ提案の予約(処理中の枠)が有効な分数。3日分の AI の時間を見て変える【v0.2.5】 |
| notice_popup_max_remaining | 3 | のこり回数がこの数以下のしきい値はポップアップ、それより上は小さく表示【v0.2.5】 |
| recipe_master_generation | 1〜 | レシピ検索キャッシュの世代(下)。**マイグレーションではなく seed で作る**【v1.4 #187】 |

- プランによらない数字をここに1か所で持つ(11/15 決定「回数は1か所で管理し、あとから変えられるように」)
- `trial_daily_photo_limit` は、画面に直接書かず、API(今月の利用)からもらって出す【v1.4 #164】
- **`recipe_master_generation`(レシピ検索キャッシュの世代)**【v1.4 #187】
  - 食事提案の中のレシピ検索の結果は、Redis に5分だけ置く。キーに家庭 ID・この世代・在庫の小分類・調理モード・調理時間の上限が入る。在庫の数・期限・家族・提案のデータは Redis に入れない
  - 行は、初めて `seed.py` を流したときに 1 で作る。そのあとは、レシピ(`recipes`・`recipe_ingredients`・`recipe_tags`・`recipe_alternatives`)を seed で直すたびに、**同じトランザクションで +1** する。失敗したら世代もレシピもいっしょにもどる
  - 検索の間は、この行を共有ロック(`FOR SHARE`)で読む。だから seed の途中のレシピが、新しい世代のキャッシュに入らない。家庭の行ロック(#138)とは別の行なのでぶつからない
  - 行がない・値がおかしい(1 未満など)ときは、キャッシュを使わず DB を直接検索する。自動では直さない
  - **キャッシュの無効化**:レシピの表や `food_tags` を seed 以外(SQL など)で直すときは、同じトランザクションで世代を +1 する(`UPDATE app_settings SET value = value + 1 WHERE key = 'recipe_master_generation' AND value BETWEEN 1 AND 2147483646`、1行だけ更新されたのを確かめてから COMMIT)。DB を前の状態にもどしたときは、`APP_ENV` を新しい値にしてキャッシュの置き場所を分ける。くわしい手順は backend/README「レシピ検索キャッシュ」

### 4-10c. age_groups(年齢区分と人数の換算・マスター)【11/15 決定・v0.4 で表を作った】

> 買い物リストの計算で使うので、家族の表(`family_members`)より先にマイグレーション 0005 で作った。`CHECK (portion >= 0)`

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| code | varchar(20) | NO | | 主キー。`adult`/`elementary`/`preschool`/`infant` |
| name | varchar(20) | NO | | 大人/小学生/未就学児(3歳以上)/0〜2歳 |
| portion | numeric(3,1) | NO | | 何人分として数えるか |
| sort_order | smallint | NO | 0 | |

初期データ(東京備蓄ナビの数値を参考にした 11/15 の決定):

| code | name | portion |
| --- | --- | --- |
| adult | 大人 | 1.0 |
| elementary | 小学生 | 0.8 |
| preschool | 未就学児(3歳以上) | 0.8 |
| infant | 0〜2歳 | 0.0 |

- 11/15 の決定は「子ども(3歳〜小学6年生)= 0.8」なので、小学生・未就学児(3歳以上)をどちらも 0.8 にした
- 0〜2歳は、東京備蓄ナビにならって **0**(ごはんの量に数えない。料理は提案しない)
- ミルク・離乳食は、大分類「ミルク・離乳食(0〜2歳)」の在庫として登録する。3日分の画面では、家族に0〜2歳がいるときだけ在庫の数を出す(離乳食は〇食分、ミルクは〇本・〇個)。足りない数の目安はあとで決める【11/15 夜 決定】
- 画面(UI-004)の区分にも「0〜2歳」を足す【11/15 夜 決定】
- **水は `portion` を使わない**:水のめやすは、0〜2歳もふくめて家族の実人数×1人1日3L で数える(粉ミルク・離乳食の分もふくむ)。調理の水は3Lの内訳で、二重に足さない。計算は API(ゆり)【11/16 決定】

### 4-10e. stockpile_groups(備蓄のめやすのグループ・マスター)【v0.4 追加】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| code | varchar(20) | NO | | 主キー |
| name | varchar(20) | NO | | 画面の名前 |
| daily_amount | numeric(6,1) | NO | | 1人1日の量。`CHECK (daily_amount > 0)` |
| amount_unit | varchar(10) | NO | | `ml`(水)/`meal`(食)/`times`(回)。`CHECK` |
| uses_age_portion | boolean | NO | true | true=年齢の換算(`age_groups.portion`)を使う/false=家族の実人数で数える(水) |
| sort_order | smallint | NO | 0 | |

初期データ(**仮の基準 v0.1**。数字はコードに書かず、この表だけ直す):

| code | name | daily_amount | amount_unit | uses_age_portion |
| --- | --- | --- | --- | --- |
| water | 水・飲み物 | 3000 | ml | false |
| staple | 主食 | 3 | meal | true |
| main_dish | 主菜 | 3 | meal | true |
| side_dish | 副菜 | 2 | meal | true |
| ready_to_eat | そのまま食べられる物 | 1 | times | true |

- `water` の名前は「水・飲み物」(v1.0・0014 でモック v1.0 に合わせた)。ただし数えるのは小分類 `drinking_water`(水)だけで、`tea_and_drinks`(お茶・飲み物)は今までどおり数えない
- **計算は API**(DB は数字を持つだけ):必要な量 = `daily_amount` ×(`uses_age_portion` なら `age_groups.portion` の合計、ちがえば家族の実人数)× 日数(3日/7日)。**整数に切り上げる**
  - 例:大人2人+子ども1人+0〜2歳1人で3日分 → 主食 3×(1.0+1.0+0.8+0)×3 = 25.2 → **26食**/水 3000×4人×3 = **36000ml**
  - 子ども 0.8・0〜2歳 0 は `age_groups.portion`。水は 0〜2歳もふくめて1人3L(11/16 決定)
- どの小分類をどのグループに数えるかは `subcategories.stockpile_group_code`(4-7)
- 基準が変わったら `UPDATE stockpile_groups SET daily_amount = ... WHERE code = ...` だけでよい

### 4-10f. stripe_webhook_events(Stripe の通知を受けとった記録)【v0.8 11/30 決定・0012 で作った】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| stripe_event_id | varchar(255) | NO | | Stripe の通知 ID(`evt_...`)。**UNIQUE** |
| event_type | varchar(100) | NO | | 通知の種類(例:`checkout.session.completed`・`customer.subscription.deleted`) |
| received_at | timestamptz | NO | now() | 受けとった日時 |
| processed_at | timestamptz | YES | | 処理が終わった日時。NULL=まだ終わっていない(とちゅうで失敗したときも NULL のまま) |

- Stripe は同じ通知を2回以上送ることがある(返事が遅れたとき など)。`stripe_event_id` の UNIQUE で、同じ通知でプランを2回変えないようにする
- 流れ(案。決済の担当=ひとみが実装するときに決めてよい):署名を確かめる → この表に INSERT(同じ ID がもうあって `processed_at` が入っていれば、処理せずに 200 を返す)→ プランなどを直す → `processed_at` を入れる
- 家庭への外部キーは持たない(家庭が消えても、どの通知を処理したかは残す)。中身(通知の JSON)は保存しない(Stripe の画面で見られる)
- CHECK:`stripe_event_id <> ''`・`event_type <> ''`

### 4-11. recipes(レシピ)【データはひとみが用意】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー。**API・AI Agent で使うレシピの ID** は、この数字を文字列にしたもの(例:`"17"`)。AI が返した ID は、プログラムでこの表にあるか確かめる |
| code | varchar(50) | NO | | **seed 用のコード**(例:`R017`。#33 の JSON の ID)。UNIQUE。seed を入れ直しても同じレシピを指せるように、データを入れる人が付ける。API・AI Agent では使わない【v0.3.1・v0.4 で書き分け】 |
| name | varchar(50) | NO | | レシピ名 |
| servings | smallint | NO | | 何人分(大人1人=1 で数える案) |
| cook_minutes | smallint | NO | | 調理時間(分)。アルファ米を水やお湯でもどす待ち時間は入れない【v1.4 #190】 |
| steps | jsonb | NO | | 手順の文の配列(例:`["お湯をわかす", "…"]`) |
| meal_slots | varchar(30) | YES | | 向いている食事(`breakfast,lunch,dinner`)。**列は残して、MVP では空のまま使わない**(WANT で使うときにデータを入れるだけで済む。MVP の3日分は「1食の主メニューになるか」と、同じ在庫を使いすぎないかで組む)【v0.2.5 11/19 決定⑨】 |
| can_be_main_meal | boolean | NO | true | 1食の主メニューになるか(デザートだけで1食にしない)【11/15 決定・AI 検証と同じ名前】 |
| cooking_method | varchar(20) | NO | | 作り方の種類。`非加熱`/`湯せん`/`湯沸かし・茹でる・煮る`/`炒める`/`電子レンジ` の5つ【11/15 決定・AI 検証と同じ値・v0.8 で `電子レンジ` を足した(ひとみ #118)】 |
| uses_fire | boolean | NO | | 火を使う |
| uses_microwave | boolean | NO | false | 電子レンジを使う(**「火を使わない」には入れない**。11/12 決定) |
| uses_cooking_water | boolean | NO | | 調理に水を使う |
| cooking_water_ml | integer | NO | 0 | 調理に使う水の量(ml)。API のレシピ詳細・3日分の `cooking_water_ml` と同じ名前 |
| has_staple | boolean | NO | | 主食が入っている |
| has_protein | boolean | NO | | たんぱく源が入っている |
| has_vegetable | boolean | NO | | 野菜が入っている |
| note | text | YES | | 注意書き(例:「温めずに食べられる商品だけ」「長い停電のあとマヨネーズは使わない」)。#33 の JSON の `note`。なければ NULL【v0.4】 |

- `cooking_method` は AI 検証のデータ(`experiments/recipe-agent`)の値をそのまま使う。`CHECK (cooking_method IN ('非加熱','湯せん','湯沸かし・茹でる・煮る','炒める','電子レンジ'))`。「非加熱」には水戻しもふくむ。`電子レンジ` のレシピは `uses_microwave = true` にする【v0.8】
- ほかの CHECK【v0.3.1】:`servings > 0`・`cook_minutes >= 0`・`cooking_water_ml >= 0`・調理の水を使わないときは `cooking_water_ml = 0`・`steps` は配列
- `cooking_water_ml` は `servings` 人分の量【v0.3.1】
- 「火を使わない」= `uses_fire = false AND uses_microwave = false`
- 「調理の水を使わない」= `uses_cooking_water = false`
- 主食/たんぱく源/野菜は、材料から自動で出すより、レシピを作る人が入れるほうがまちがいが少ないので、カラムで持つ案

### 4-12. recipe_ingredients(レシピの材料)【データはひとみが用意】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| recipe_id | bigint | NO | | `recipes.id`(`ON DELETE CASCADE`) |
| name | varchar(50) | NO | | 画面に出す材料名(例:さば缶・にんじん) |
| from_stock | boolean | NO | | true=在庫から使う/false=追加で用意する食材 |
| category_id | bigint | YES | | 在庫と合わせる大分類(`from_stock` のとき) |
| subcategory_id | bigint | YES | | 在庫と合わせる小分類(例:魚の缶詰) |
| amount | numeric(6,2) | YES | | 何人分あたりの量(`recipes.servings` 分) |
| unit_id | bigint | YES | | 単位。在庫の単位と同じなら「作った」で自動で減らす |

- レシピは「食材分類」で材料を書き、どの家庭の在庫にも当てはまるようにする(要件 8章)
- 在庫と合わせるのは**小分類だけ**【11/16 ゆりの案】
  - 小分類が同じ → レシピの材料として使える
  - 在庫の小分類が入っていない → 大分類だけで自動では合わせない
  - 分類がわからない → 「分類の確認が必要」として扱う
- そのため、レシピの材料(`from_stock = true`)には、かならず `subcategory_id` を入れる(CHECK でも確かめる【v0.3.1】)。`amount` は NULL か 0 より大きい
- `recipes.servings` は「大人1人=1」で数える。家族の人数(`age_groups.portion` の合計)で量を何倍にするか計算する

### 4-12b. recipe_tags(レシピのタグ)【11/15 決定】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| recipe_id | bigint | NO | | `recipes.id`(`ON DELETE CASCADE`) |
| tag_code | varchar(30) | NO | | `food_tags.code`(例:`curry`・`dessert`)【v0.2.3 文字からコードに変更】 |

- 主キーは(`recipe_id`, `tag_code`)
- 苦手な物(`member_dislikes.tag_code`)とコードどうしでくらべる

### 4-12a. food_tags(食べ物のタグ・マスター)【v0.2.3 追加】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| code | varchar(30) | NO | | 主キー(例:`curry`/`spicy`/`dessert`) |
| name | varchar(20) | NO | | 画面の名前(例:カレー/からい/デザート) |
| kind | varchar(20) | NO | | `ingredient`(食材)/`flavor`(味付け)/`other`(デザートなど、苦手な物の候補には出さない) |
| group_code | varchar(30) | YES | | `food_tag_groups.code`。苦手な物の画面で、どのグループの中に出すか。食材(`ingredient`)だけ入れられる(`CHECK (group_code IS NULL OR kind = 'ingredient')`)【v0.4】 |
| sort_order | smallint | NO | 0 | |

- 苦手な物の候補と、レシピのタグで**同じ一覧**を使う
- 中身はレシピのデータといっしょにひとみが用意する。足すときは小分類と同じ決まり(Discord で提案 → DB設計の一覧に足して PR)

### 4-12d. food_tag_groups(苦手な物の候補のグループ・マスター)【v0.4 追加・#32 追加の相談】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| code | varchar(30) | NO | | 主キー |
| name | varchar(20) | NO | | 画面の名前 |
| sort_order | smallint | NO | 0 | 画面での並び |

初期データ(画面のイメージのとおりの案):

| code | name |
| --- | --- |
| vegetables_mushrooms | 野菜・きのこ |
| fish_meat | 魚・肉 |
| egg_dairy_soy | 卵・乳・大豆 |
| fruit_nuts | 果物・ナッツ |
| snacks_other | おやつ・そのほか |

- 苦手な物の候補が50個近くになるので、スマホで選びやすいようにグループに分けて、開いて選ぶ形にする(ひとみ)
- どのタグをどのグループに入れるかは、タグの中身といっしょにひとみが用意する(#33)。グループの名前や数が変わったら、この表を直すだけでよい
- 使われているグループは消せない(`ON DELETE RESTRICT`)

### 4-12c. recipe_alternatives(代わりのレシピ)【11/15 決定】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| recipe_id | bigint | NO | | 元のレシピ(`ON DELETE CASCADE`) |
| alternative_recipe_id | bigint | NO | | 代わりのレシピ(例:カレー → わかめ飯とツナ) |
| dislike_tag_code | varchar(30) | YES | | どのタグが苦手なときの代わりか `food_tags.code`(例:`curry`)【v0.2.3】 |

- 主キーは(`recipe_id`, `alternative_recipe_id`)
- 自分自身を代わりにしない(`CHECK (recipe_id <> alternative_recipe_id)`)。代わりのレシピを消したら、この行も消える(`ON DELETE CASCADE`)【v0.3.1】
- 名前と形は AI 検証のデータに合わせる。ちがっていたら、レシピのデータを作るとき(ひとみ)にこちらを直す
- **`dislike_tag_code` が null の行は、食事提案では使わない**【v1.5 #223・API設計 §7-2】:代わりのレシピは、本人の苦手なタグ・主料理のタグ・この `dislike_tag_code` の3つが合うときだけ使う。null(どのタグの代わりかわからない)の行は、残してよいが提案には出ない

### 4-13. meal_plans(提案のまとまり)【v0.5 で表を作った】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー(3日分のとき API の `plan_id`) |
| household_id | bigint | NO | | `households.id` |
| kind | varchar(20) | NO | | `today`(今日のごはん = `POST /v1/meal-suggestions`)/`three_days`(3日分 = `POST /v1/meal-plans`) |
| mode | varchar(20) | NO | 'normal' | `normal`/`no_fire`/`no_cooking_water`(API の `mode` と同じ) |
| status | varchar(30) | NO | | `success`/`partial`/`not_found` など(API 7-2 の状態) |
| requested_meals | smallint | YES | | 3日分で組みたかった食数(9) |
| planned_meals | smallint | YES | | 組めた食数(0〜9) |
| message | varchar(200) | YES | | 「7食まで組めました」など |
| cooking_water_ml | integer | YES | | 3日分で使う調理の水の合計(プログラムで計算。わからないときは NULL) |
| expires_at | timestamptz | YES | | この提案が使えなくなる日時(API の `SUGGESTION_EXPIRED`)【C-01】 |

- 保存する理由:下のタブ「3日分」を開いたとき**毎回 AI を呼ばずに前の結果を出せる**/レシピ詳細と「作った」で、**提案したときと同じ在庫の割り当て**を使える(API 7-5・7-6)
- 案:家庭・`kind`・`mode` ごとに**最新の1つだけ**使う。新しく作ったら古い物は「作った」の記録から参照されていなければ消す【C-01】
- **残すのは候補ぜんぶ**(今日のごはんの3つの候補・3日分の各食)。選んだレシピだけではない(どれを作るかは「作った」で分かる)【v0.5】
- CHECK【v0.5】:`kind IN ('today','three_days')`・`mode IN ('normal','no_fire','no_cooking_water')`・`status IN ('success','partial','not_found')`(**返せた提案だけ保存**。`validation_failed` などは保存しない)・`requested_meals` は 1〜9・`planned_meals` は 0〜9 で `requested_meals` 以下・`cooking_water_ml >= 0`

### 4-14. meal_plan_items(1食ずつ = API の suggestion_id)【v0.5 で表を作った】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー = API の **`suggestion_id`**(今日のごはんの1候補/3日分の1食) |
| meal_plan_id | bigint | NO | | `meal_plans.id`(`ON DELETE CASCADE`) |
| rank | smallint | YES | | 今日のごはんの何番目の候補か(1〜3) |
| day | smallint | YES | | 3日分の何日目か(1〜3) |
| meal | varchar(10) | YES | | `breakfast`/`lunch`/`dinner`(API `meal`) |
| recipe_id | bigint | NO | | `recipes.id` |
| servings | numeric(4,1) | NO | | 何人分作るか |
| reason | varchar(100) | YES | | 短い理由(例:「たらこソースの期限が近いため」) |
| calculation_snapshot | jsonb | YES | | 提案したときの計算の写し(主料理の対象者・追加材料・不足の情報・1食ごとの調理水量など)。画面に出すだけ【v1.1 #138】 |

- UNIQUE(`meal_plan_id`, `day`, `meal`)(同じ日・同じ時間に2つ入れない。API 7-4)
- UNIQUE(`meal_plan_id`, `rank`)(同じ順位の候補を2つ入れない)【v0.5】
- CHECK【v0.5】:`rank` は 1〜3・`day` は 1〜3・`meal IN ('breakfast','lunch','dinner')`・`day` と `meal` はセット・**`rank` か(`day`・`meal`)のどちらか1つだけ**(今日のごはん=順位/3日分=枠)・`servings > 0`
- `recipe_id` は `ON DELETE RESTRICT`(提案で使っているレシピは消せない。レシピの seed を入れ直すときは `code` で UPDATE する)【v0.5】
- **`calculation_snapshot` の使い方**【v1.1 #138 ゆり①】
  - 画面(レシピ詳細・3日分)に出すだけの情報を入れる。**検索・集計には使わない**(使うなら列にする)
  - 「作った」で使う個数・在庫・version は入れない。今までどおり `meal_plan_stock_uses` の列に置く(2か所に持たない)
  - 家族は **ID だけ**入れ、名前は入れない(11/12 決定)。読むときは今いる家族だけにしぼる(家族を消しても写しの ID は残るため)
  - 中身の形は API(Pydantic)で見る。あとで形を変えられるように `schema_version` を入れる。DB は `CHECK (calculation_snapshot IS NULL OR jsonb_typeof(calculation_snapshot) = 'object')` だけ
  - 前からある提案の行は NULL(写しがない)
  - **人数の保存(`schema_version` 2)**【v1.8 #263】:新しい提案では、「大人1人・小学生1人」のような年齢区分別の人数(API `age_group_counts`)を、提案したときの家族の区分で数えて写しに入れる。主料理は写しの `age_group_counts`、代わりのレシピは `alternatives`(`recipe_id` と `age_group_counts` の組)に持つ。0〜2歳は数えない。保存するとき、同じトランザクションの中で家族の情報と合うかを確かめる。表・列は変えない(マイグレーションなし)
  - **人数の読み方**【v1.8 #263】:3日分・今日のごはん・保存した献立の再取得(`GET /v1/meal-suggestions`・`GET /v1/meal-plans`)・レシピ詳細(`?suggestion_id=`)は、写しに保存した人数をそのまま返す。あとで家族を変えたり消したりしても、提案したときの人数は変わらない
  - **前の写し**【v1.8 #263】:`schema_version` 1 の写しと、写しがない行(NULL)は、今までどおり読む。人数だけ null で返し、画面は人数を出さない。前のデータは書きかえない
  - それまでの形(v1.4 #195・#208・#210:返すときに写しの `member_ids` を数える/レシピ詳細は画面が今の家族で数える)は、上の v2 に置きかわった

### 4-14b. meal_plan_unfilled_slots(3日分で組めなかった枠)【v0.5.2 PR #95 ゆり①】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| meal_plan_id | bigint | NO | | `meal_plans.id`(`ON DELETE CASCADE`) |
| day | smallint | NO | | 何日目か(1〜3) |
| meal | varchar(10) | NO | | `breakfast`/`lunch`/`dinner` |
| reason_code | varchar(30) | NO | | 組めなかった理由(API の `unfilled_slots[].reason_code`。例:`INSUFFICIENT_STOCK`/`INSUFFICIENT_RECIPES`) |

- 主キーは(`meal_plan_id`, `day`, `meal`)。同じ枠は1つだけ
- **提案したときの理由を残す**:日・朝昼晩は `meal_plan_items` から計算できるが、理由は計算できないので保存する(API 7-4 の `unfilled_slots` を、AI を呼ばずにもう一度返せるように)
- 理由のコードの一覧は API で決める(在庫不足・レシピ不足・設備の条件・計算できない など)。DB は形だけ見る:`CHECK (reason_code ~ '^[A-Z][A-Z_]*$')`
- `CHECK (day BETWEEN 1 AND 3)`・`CHECK (meal IN ('breakfast','lunch','dinner'))`
- 組めた食事(`meal_plan_items`)と同じ枠を入れないこと・行の数が `9 − planned_meals` になることは、API で守る(表をまたぐため)

### 4-15. meal_plan_alternatives(苦手な人の代わり)【v0.5 で表を作った。代わりを食べる人の表は v0.6】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| meal_plan_item_id | bigint | NO | | `meal_plan_items.id`(`ON DELETE CASCADE`) |
| recipe_id | bigint | NO | | 代わりのレシピ |
| servings | numeric(4,1) | NO | | 代わりは何人分か |
| display_reason | varchar(50) | NO | | 「カレーが苦手な人はこちら」 |

meal_plan_alternative_members(代わりを食べる人)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| alternative_id | bigint | NO | | `meal_plan_alternatives.id`(`ON DELETE CASCADE`) |
| family_member_id | bigint | NO | | `family_members.id`(API の `member_ids`。`ON DELETE CASCADE`:家族の設定でその人を消したら、前の提案の割り当てからも消える) |

- 主キーは(`alternative_id`, `family_member_id`)
- 画面には**名前を出さない**。だれの代わりかは内部の ID だけで持つ(11/12 決定・API 5-1)
- v0.5 では `meal_plan_alternatives` だけ作った(`CHECK (servings > 0)`・`recipe_id` は RESTRICT)。`meal_plan_alternative_members` は `family_members` を外部キーで見るので、v0.6 で家族の表といっしょに作った(0010)
- **同じ代わりのレシピは1行にまとめる**【v1.6 #241】:新しい提案では、1食の中で同じ代わりのレシピ(`recipe_id`)を選んだ人が何人いても1行にし、`servings` は人数を足した数にする(例:0.8+1.6 → 2.4)。食べる人は `meal_plan_alternative_members` に全員入れる。包装の切り上げは今までどおり、1食・同じ在庫で足してからするので、使う量は変わらない。表は変えない(前の提案に2行で残っている物も、そのまま読める)

### 4-16. meal_plan_stock_uses(1食で使う在庫の割り当て)【v0.5 で表を作った】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| meal_plan_item_id | bigint | NO | | `meal_plan_items.id`(`ON DELETE CASCADE`) |
| stock_item_id | bigint | YES | | 使う在庫(在庫を消したら NULL) |
| stock_version | integer | YES | | 提案したときの在庫の `version`(あとで在庫が変わったか見る。API `stock_version`)。**あとから変えない** |
| expected_stock_version | integer | YES | | 「作った」でくらべる在庫の `version`。提案したときは `stock_version` と同じ。3日分で前の食事を作ったら進める【v1.1 #138】 |
| quantity | integer | YES | | 使う個数(数で管理)。計算できないときは NULL。缶・本・パック・個・袋・食は**整数に切り上げて**使う(例:必要量 1.8 → 2。開けた残りを次に持ちこさない)【v1.4 #184 で個・v1.5 #224 で袋・食を足した】 |
| calculation_status | varchar(20) | NO | 'verified' | `verified`/`unknown`(計算できない物を 0 にしない) |
| stock_name | varchar(50) | NO | | 提案したときの商品名(API `stock_name`)【v0.2.1 追加】 |
| expires_on | date | YES | | 提案したときの期限(API `expires_on`)【v0.2.1 追加】 |
| expiry_precision | varchar(10) | YES | | 提案したときの期限の精度 `day`/`month`【v0.2.1 追加】 |
| unit_id | bigint | YES | | 提案したときの単位 `units.id`(API `unit_code`)【v0.2.1 追加】 |

- API の `stock_uses` を作る元。レシピ詳細(`?suggestion_id=`)と「作った」は、**この割り当てを使う**(別々に計算しない)
- **提案したときの在庫の情報を、この表に写して残す**(PR #13 ゆりの①)。あとで在庫の名前・期限・単位が変わったり、在庫が消えたりしても、レシピ詳細には提案したときの内容を出せる
- 「作った」のときは、`expected_stock_version`(NULL なら `stock_version`)と今の在庫の `version` をくらべる。ちがえば 409(`STOCK_CONFLICT`)にして、画面でもう一度確かめてもらう(古い情報のまま在庫を減らさない)【v1.1 で expected_stock_version に変えた】
- **3日分で続けて作るとき**【v1.1 #138 ゆり②】:3日分は1つの計画としてまとめて在庫を割り当てているので、順番に減らしても合計は提案どおり。だから同じ計画の中の「作った」では 409 にしない
  - 「作った」が成功したら、同じトランザクションで、**同じ計画(`meal_plan_id`)の、まだ作っていない食事の、同じ在庫の行**のうち `expected_stock_version` が減らす前の version のものだけ、減らしたあとの version にする(在庫は FOR UPDATE 済み)
  - `stock_version`(提案したとき)は変えない。手入力の直し・別の提案での変更は、今までどおり 409 になる
  - **今日のごはん(`kind = today`)は進めない**。候補ごとに別々に割り当てているため(1つ作ったら、ほかの候補は今までどおり 409)
  - 3日分の調理順は自由(どの順でも減らす合計は同じ)
  - 0015 では、前からある行の `expected_stock_version` に `stock_version` を入れた
- 3日分の合計(`stock_usage_totals`)は、この表を在庫ごとに足して出す
- CHECK【v0.5】:`calculation_status IN ('verified','unknown')`・`quantity` は NULL か 1 以上・**`unknown` のときは `quantity` を NULL**(0 にしない)・`stock_version >= 1`・`expiry_precision IN ('day','month')`
- CHECK【v1.1】:`expected_stock_version >= 1`・`expected_stock_version >= stock_version`(version はふえるだけ。どちらかが NULL のときは見ない)

### 4-17. cook_logs / cook_log_items(「作った」の記録)【v0.5 で表を作った】

cook_logs(API `completion_id`)

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー = API の `completion_id` |
| household_id | bigint | NO | | `households.id` |
| meal_plan_item_id | bigint | YES | | どの提案(`suggestion_id`)を作ったか(`ON DELETE SET NULL`) |
| recipe_id | bigint | NO | | 作ったレシピ(`ON DELETE RESTRICT`) |
| servings | numeric(4,1) | NO | | 何人分作ったか(提案の `servings` を写す。提案が消えても分かるように)【v0.5】 |
| suggestion_id | bigint | NO | | 作ったときの `suggestion_id`(= `meal_plan_item_id`)。**外部キーにしない**ので、提案が消えても残る。`CHECK (meal_plan_item_id IS NULL OR meal_plan_item_id = suggestion_id)`【v0.5.2 PR #95 ゆり②】 |
| idempotency_key | varchar(100) | NO | | 1回の「作った」ごとのキー。UNIQUE(`household_id`, `idempotency_key`) で2回減らさない(API 7-6) |
| request_hash | varchar(64) | NO | | 送られた内容のハッシュ。同じキーで内容がちがえば 409 |
| status | varchar(20) | NO | 'completed' | `completed`(いまはこれだけ。`CHECK`)【v0.5】 |
| cooked_at | timestamptz | NO | now() | 作った日時 |

cook_log_items

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| cook_log_id | bigint | NO | | `cook_logs.id`(`ON DELETE CASCADE`) |
| stock_item_id | bigint | YES | | 減らした在庫の ID。**外部キーにしない**(在庫を消しても ID が残り、同じキーの再送で1回目と同じ `stock_id` を返せる)【v0.2.2】 |
| requested_quantity | integer | YES | | 減らしたかった個数 |
| deducted_quantity | integer | YES | | 実際に減らした個数 |
| shortage_quantity | integer | YES | | 足りなかった個数(計算できないときは NULL) |
| remaining_level_after | varchar(10) | YES | | 使ったあとの残量(大袋) |
| quantity_after | integer | YES | | 減らしたあとの個数(数で管理。API `updated_stocks[].quantity`)【v0.2.1 追加】 |
| version_after | integer | YES | | 減らしたあとの在庫の `version`(API `updated_stocks[].version`)【v0.2.1 追加】 |
| unit_id | bigint | YES | | そのときの単位 `units.id`(API `unit_code`)【v0.2.1 追加】 |
| reason_code | varchar(30) | YES | | 足りなかった理由 `INSUFFICIENT_STOCK`/`CALCULATION_UNKNOWN`(足りたときは NULL)【v0.2.1 追加】 |

- 1回目は結果を保存し、同じキーでもう一度送られたら、在庫は減らさずにこの記録を返す(API 7-6)
- **1回目の返事(`updated_stocks`・`shortages`)は、`cook_logs` と `cook_log_items` だけで作れるようにする**(PR #13 ゆりの②)。あとで在庫が変わったり消えたりしても、今の在庫は見ずに、記録した「そのときの値」を返す
- CHECK【v0.5】:個数はマイナスにしない(`requested_quantity`・`deducted_quantity`・`shortage_quantity`・`quantity_after` は 0 以上)・`version_after >= 1`・**3つともわかるときは「減らしたかった数 = 減らした数 + 足りなかった数」**・`remaining_level_after IN ('full','half','low','empty')`・`reason_code IN ('INSUFFICIENT_STOCK','CALCULATION_UNKNOWN')`・**足りなかったとき(`shortage_quantity > 0`)は理由を必ず入れる**・`cook_logs.servings > 0`
- 「作った」の記録は、提案が消えても残す(`meal_plan_item_id` は SET NULL)。何人分かは `cook_logs.servings`、どの提案からかは `suggestion_id` で分かる【v0.5・v0.5.2】
- **同じキーで再送されたときの `suggestion_id`**【v0.5.2 PR #95 ゆり②】:`meal_plan_item_id` は JOIN 用で、提案が消えると NULL になる。1回目の返事の `suggestion_id` は、いつも `cook_logs.suggestion_id` から返す(在庫 ID を `cook_log_items.stock_item_id` に残すのと同じ考え)
  ```sql
  SELECT id AS completion_id, status, suggestion_id FROM cook_logs
  WHERE household_id = :hid AND idempotency_key = :key;
  ```
  - 見つかって `request_hash` が同じ → `cook_log_items` とあわせて1回目の結果を返す(提案が消えていても、在庫を見ずに返す)
  - `request_hash` がちがう → 409 `IDEMPOTENCY_CONFLICT`
- **同じ1食をもう一度「作った」にはできない**【v1.3 #138】:割り当ては1回分なので、もう一度作るときは新しく提案する。ちがうキーで同じ `suggestion_id` を送ると、API が家庭の行をロックしてから `cook_logs` を見て 409 `SUGGESTION_ALREADY_COOKED` にする。DB の UNIQUE(`household_id`, `suggestion_id`)は入れない(API で止めているため)
- v0.1 では「MVP にいるか相談」としていたが、API 設計の二重減算の防ぎ方(C-02)に必要なので**入れる**案に変更

### 4-18. shopping_lists / shopping_list_items(買い物リスト)【v0.4 追加・11/28 ゆりの案】

shopping_lists

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| id | bigint | NO | identity | 主キー |
| household_id | bigint | NO | | `households.id`(`ON DELETE CASCADE`) |
| days | smallint | NO | | 何日分か。`CHECK (days IN (3, 7))` |
| member_count | smallint | NO | | 計算したときの家族の実人数(水の計算)。`CHECK (>= 0)` |
| total_portion | numeric(4,1) | NO | | 計算したときのごはんの人数(`age_groups.portion` の合計)。`CHECK (>= 0)` |
| calculated_at | timestamptz | NO | now() | 計算した日時(画面に出す) |

- UNIQUE(`household_id`, `days`):家庭・日数ごとに**最新の1つだけ**。利用者が「再計算」したら同じ行を上書きして、`calculated_at` を新しくする
- `member_count`・`total_portion` は、あとで家族の設定が変わったか(再計算をすすめるか)を見るために残す

shopping_list_items

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| shopping_list_id | bigint | NO | | `shopping_lists.id`(`ON DELETE CASCADE`) |
| stockpile_group_code | varchar(20) | NO | | `stockpile_groups.code`(`ON DELETE RESTRICT`) |
| amount_unit | varchar(10) | NO | | 計算したときの単位(`ml`/`meal`/`times`) |
| required_amount | bigint | NO | | 必要な量(切り上げた整数)。`CHECK (>= 0)` |
| stock_amount | bigint | YES | | いまの在庫の量(整数)。わからないとき(中身の量が入っていない など)は NULL。`CHECK (>= 0)` |
| shortage_amount | bigint | YES | | 足りない量(`max(必要 − 在庫, 0)`)。在庫がわからないときは NULL。`CHECK (>= 0)` |
| stock_unknown_reasons | varchar(50)[] | NO | '{}' | 在庫がわからない理由のコード(再表示のときも画面に出せるように)。**1つのグループに複数入る**。在庫がわかるときは空の配列 `[]`【v0.4 PR #88 ゆり・v0.8 で1つ → 複数(ゆり #84 ②)】 |

- 主キーは(`shopping_list_id`, `stockpile_group_code`)
- **わからない物を 0 にしない**:`CHECK (stock_amount IS NOT NULL OR shortage_amount IS NULL)`(API 3-1・ゆりの `sum_amounts` と同じ考え)
- **わからない理由は必ず入れる**:`CHECK ((stock_amount IS NULL) = (cardinality(stock_unknown_reasons) > 0))`。配列の中に NULL・空の文字は入れない(CHECK)。同じ理由は API で1つにまとめてから入れる。コードは API で決める(案:`bulk_remaining` 大袋で残りの量がわからない/`no_content_amount` 中身の量が入っていない/`not_convertible` 換算できない)
- **量の型を bigint にした理由**(PR #88 ゆり):今の API で入れられる中身の量(`numeric(8,2)`)×数量(999 まで)を家族の在庫で足すと、水(ml)の合計が integer の上限(約21億)をこえることがあるため
- **小数の扱い**(案):DB には整数だけを入れる。必要な量と足りない量は切り上げ、在庫の量は切り捨て(足りない量を少なく見せないため)。API で整数にしてから入れる
- 再計算で同じグループの行を入れかえると、SQLAlchemy では UPDATE になる。在庫がわかるようになったときは `stock_unknown_reasons=[]` も書く
- **計算は API、結果を DB に保存**(11/28 ゆりの案):開くたびに計算しない。在庫が変わっても自動では計算し直さず、利用者が再計算する
- **お試しが終わったあと**は、保存した買い物リストを見るだけ(再計算は API で止める)。DB の行は消さない【v1.4 で決まった。API設計 §7-9・#94】
- 単位を写して残すのは、あとでグループの単位が変わっても、保存した結果の意味が変わらないようにするため

shopping_list_unclassified_stocks(分類の確認が必要な在庫)【v0.8 ゆり #84 ②・#123 のコメント】

| カラム名 | 型 | NULL | デフォルト | 説明 |
| --- | --- | --- | --- | --- |
| shopping_list_id | bigint | NO | | `shopping_lists.id`(`ON DELETE CASCADE`) |
| stock_item_id | bigint | NO | | `stock_items.id`(`ON DELETE CASCADE`)。小分類が入っていない(どのグループにも数えられない)在庫 |

- 主キーは(`shopping_list_id`, `stock_item_id`)。計算したときに API が入れ、再計算で入れかえる
- もう一度開いたときも、どの在庫が「分類の確認が必要」かを出せる(12/2 えな・ゆりの接続相談)。数は行の数で数える
- 在庫を消したら、この行も消える(消えた在庫は出さない)。在庫とリストが同じ家庭かは API で確かめる(表をまたぐため)

## 5. インデックス・制約

| テーブル | 内容 |
| --- | --- |
| users | UNIQUE(`firebase_uid`)/INDEX(`household_id`) |
| photo_scans | INDEX(`household_id`, `scanned_at`)(今月の回数・お試しの今日の回数を数える) |
| suggestion_uses | INDEX(`household_id`, `used_at`)(今月のレシピ提案の回数を数える)【v0.2.4】 |
| usage_notices | UNIQUE(`household_id`, `kind`, `year_month`, `remaining`)【v0.2.4】 |
| households | `plan_code` → `plans.code`(外部キー) |
| family_members | `age_group` → `age_groups.code`(外部キー) |
| recipes | UNIQUE(`code`)/`CHECK (cooking_method IN (...5つ))`【v0.8 で5つ】 |
| family_members | INDEX(`household_id`)【v0.6】 |
| member_dislikes | UNIQUE(`family_member_id`, `kind`, `name`)/上の CHECK 制約【v0.6】 |
| meal_plan_alternative_members | 主キー(`alternative_id`, `family_member_id`)【v0.6】 |
| stock_items | INDEX(`household_id`, `expires_on`)(在庫一覧の「期限が近い順」と、提案の「1か月以内」に使う)/上の CHECK 制約 |
| stock_tags | UNIQUE(`household_id`, `name`)/上の CHECK 制約【v0.7】 |
| stock_item_tags | 主キー(`stock_item_id`, `tag_id`)【v0.7】 |
| categories・subcategories・units・storage_locations | UNIQUE(`code`)(API は code でやりとりする) |
| subcategories | INDEX(`category_id`) |
| recipe_ingredients | INDEX(`recipe_id`)/INDEX(`subcategory_id`) |
| meal_plans | INDEX(`household_id`, `kind`, `mode`) |
| meal_plan_items | UNIQUE(`meal_plan_id`, `day`, `meal`) |
| cook_logs | UNIQUE(`household_id`, `idempotency_key`) |
| shopping_lists | UNIQUE(`household_id`, `days`)【v0.4】 |
| plans | UNIQUE(`stripe_price_id`)【v0.4】 |
| stripe_webhook_events | UNIQUE(`stripe_event_id`)【v0.8】 |
| 外部キー | 家庭のデータは `households` に `ON DELETE CASCADE`。マスターへの外部キーは `ON DELETE RESTRICT`(使われている分類は消せない) |

### 外部キーのインデックス【v0.2.3 講師の指摘③を反映】

PostgreSQL は、主キーと UNIQUE には自動でインデックスを作るが、**外部キーの列には作らない**。インデックスがないと、親の行を消すとき(`CASCADE`/`SET NULL`)や JOIN で、子のテーブルを全部見に行くので遅くなる。

**決まり:外部キーの列には、かならずインデックスを作る。**ただし、その列が先頭に来る主キー・UNIQUE・複合インデックスがすでにあれば作らない。

| テーブル | 足す INDEX | おもな使いみち |
| --- | --- | --- |
| households | `plan_code` | プランのマスターの確認 |
| family_members | `age_group` | 年齢区分のマスターの確認 |
| member_dislikes | `tag_code` | タグのマスターの確認 |
| stock_items | `category_id`/`subcategory_id`/`unit_id`/`storage_location_id`/`item_template_id` | 小分類で照らし合わせる(提案)・マスターの確認・ひな形を消すとき(SET NULL) |
| item_templates | `category_id`/`subcategory_id`/`unit_id` | マスターの確認 |
| recipe_ingredients | `category_id`/`unit_id` | (`recipe_id`・`subcategory_id` はもうある) |
| recipe_tags | `tag_code` | タグで探す(`recipe_id` は主キーの先頭なので OK) |
| recipe_alternatives | `alternative_recipe_id`/`dislike_tag_code` | (`recipe_id` は主キーの先頭なので OK) |
| meal_plan_items | `recipe_id` | (`meal_plan_id` は UNIQUE の先頭なので OK) |
| meal_plan_alternatives | `meal_plan_item_id`/`recipe_id` | 1食の代わりを取り出す・提案を消すとき(CASCADE) |
| meal_plan_alternative_members | `family_member_id` | 家族の PUT(全件置換)で人を消すとき(CASCADE) |
| meal_plan_stock_uses | `meal_plan_item_id`/`stock_item_id`/`unit_id` | レシピ詳細・「作った」で1食の割り当てを取り出す/在庫を消すとき(SET NULL) |
| cook_logs | `meal_plan_item_id`/`recipe_id` | 提案を消すとき(SET NULL) |
| cook_log_items | `cook_log_id`/`unit_id` | 同じキーの再送で1回目の結果を作るとき |
| subcategories | `stockpile_group_code`【v0.4】 | グループの小分類を取り出す(買い物リスト) |
| food_tags | `group_code`【v0.4】 | グループの候補を取り出す(苦手な物の画面) |
| member_dislikes | `group_code`【v0.4・v0.6 で作った】 | マスターの確認 |
| stock_item_tags | `tag_id`【v0.7】 | タグでしぼる・タグを消すとき(CASCADE)(`stock_item_id` は主キーの先頭なので OK。`stock_tags.household_id` は UNIQUE の先頭なので OK) |
| shopping_list_items | `stockpile_group_code`【v0.4】 | マスターの確認(`shopping_list_id` は主キーの先頭なので OK) |
| shopping_list_unclassified_stocks | `stock_item_id`【v0.8】 | 在庫を消すとき(CASCADE)(`shopping_list_id` は主キーの先頭なので OK) |

もうあるので足さない物:`users.household_id`・`photo_scans`(`household_id, scanned_at`)・`suggestion_uses`(`household_id, used_at`)・`usage_notices`(UNIQUE の先頭)・`family_members.household_id`・`member_dislikes.family_member_id`(UNIQUE の先頭)・`stock_items.household_id`(`household_id, expires_on` の先頭)・`subcategories.category_id`・`meal_plans.household_id`・`cook_logs.household_id`(UNIQUE の先頭)・`shopping_lists.household_id`(UNIQUE の先頭)【v0.4】。`cook_log_items.stock_item_id` は外部キーにしていない(v0.2.2)

## 6. データ保持・整合性ルール

- **ほかの家庭のデータには触れられない**:家庭のテーブルは、読む・直す・消すときにかならず `household_id` でしぼる。親経由のテーブル(`member_dislikes`・`meal_plan_items` など)は、親の `household_id` を確かめてから触る。API から来た `suggestion_id`・`member_id`・在庫 ID も同じ。ほかの家庭の ID は、ない物と同じ 404 にする【v1.4】
- **同時に直したとき**:在庫を直すときは `WHERE id = :id AND household_id = :hid AND version = :expected_version` で更新し、0件なら 409(API 3-4)
- **在庫はマイナスにしない**:「作った」では、1つのトランザクションの中で、`meal_plan_stock_uses` の割り当てどおりに在庫を減らし、`cook_logs` を書く。途中だけ減った状態は作らない(API 7-6)
  ```sql
  -- 例:割り当てた在庫をロックして、version が変わっていないか確かめる
  SELECT id, quantity, version FROM stock_items
  WHERE household_id = :hid AND id = ANY(:stock_ids)
  ORDER BY expires_on, id
  FOR UPDATE;
  ```
- **足りないとき**【11/15 決定】:「作った」の確認ポップアップで、減らす在庫・数と**足りない数**を出す。「減らす」を押したら0まで減らし(0未満にしない)、「やめる」なら何も変えない。`cook_log_items` に要求量・実際に減らした量・足りなかった量を残す
- **期限切れの判定**【11/15 決定】:`expires_on < 今日(日本時間)` を期限切れにする。**期限の当日はまだ切れていない**。年・月だけの物は月末の日まで OK
- **提案に出さない在庫**【11/15 決定】:期限切れの在庫は、消費期限でも賞味期限でも提案に使わない(一覧には赤で残す)。なので提案では `expiry_type` を見なくてよい
- **数量が0・大袋が「なくなった」になった在庫**:自動で消さずに一覧に残し、利用者が消す【11/15 決定】。期限は消さずに残す。0 で新しく登録するときは期限なしでもよい【v0.4】
- **0004 にもどすとき**【v0.4 PR #88 ゆり】:期限なしの在庫があると、0005 の downgrade はエラーで止まる(勝手に日付を入れると、元の情報が消えるため)。期限を入れるか在庫を消してからもどす
- **期限**:年・月だけの物は月末の日で保存し、「1か月以内」の判定もその日で行う(日本時間)
- **写真**:保存しない。読み取りの結果は、利用者が保存したときに `stock_items` に入るだけ
- **家庭を消すとき**:`households` を消すと、在庫・家族・提案・作ったの記録もいっしょに消える。Firebase 側のユーザーを消す流れは【未決定】

## 7. 決まったこと・まだ決まっていないこと

### 11/15 に決まったこと(この版に反映ずみ)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| 項目の名前を API にそろえる・suggestion_id・二重減算・家庭の初期化・分類(C-01/02/04/09/10) | ゆりの確認ずみ(PR #13) | 4章 |
| 期限切れの判定 | 当日はまだ切れていない。翌日から期限切れ | 6章 |
| 期限切れの在庫を提案に使うか | 消費期限・賞味期限とも使わない | 6章 |
| 0個・なくなった在庫 | 一覧に残し、利用者が消す | 6章 |
| 保管場所 | 冷蔵庫・冷凍庫を足す | 4-9 |
| 在庫が足りないとき | 確認ポップアップで足りない数を出し、「減らす」で0まで減らす | 6章・4-17 |
| 人数の換算 | 大人1.0・子ども(3歳〜小6)0.8。0〜2歳は 0(東京備蓄ナビ) | 4-10c |
| 中身の量 | 入れなくてもよい。ひな形には最初から入れる | 4-5・4-10 |
| レシピの4項目 | タグ・代わりのレシピ・can_be_main_meal・cooking_method(AI 検証にそろえる) | 4-11・4-12b・4-12c |
| プラン | 無料・ライト・ファミリー。有料は月払い・自動更新。解約しても月末まで使える | 4-1・4-10b |
| 写真の回数 | 無料 月5回・ライト 月30回・ファミリー 撮り放題(暫定)→ **11/18 にファミリーは月100回に変更**。DB で1か所に。使い切っても手入力はできる | 4-10b・4-2b |
| 登録後1週間 | 撮り放題 → **11/18 に「写真は1日30回まで」に変更**。家族の条件を入れたあとにポップアップを1回 | 4-1 |
| 小分類 | お題の25+ミルク・離乳食の2=27種類(11/16)→ **11/21 に36種類に変更** | 4-7 |
| 小分類の一覧の管理 | たたき台はえな、DB設計への反映はぱん(11/16) | 4-7 |
| レシピの材料と在庫の合わせ方 | 小分類が同じときだけ使う(11/16 ゆりの案) | 4-12 |
| 0〜2歳の水 | ごはんは0人分だが、水は1人1日3Lで数える(家族の実人数。11/16) | 4-10c |
| 写真の回数の数え方(講師の指摘①) | 入力候補が出たときだけ1回。家庭の行をロックして枠を確保 → 確定/戻す(11/16 ひとみ・えな・ゆり)。`is_counted = false` は11/18 からお試しのときだけ | 4-2b |
| 苦手な物のくらべ方(講師の指摘②) | 候補から選んだときだけコード(`tag_code`)。くらべるのはコードどうしだけ(11/16 ひとみ・えな) | 4-4・4-12a |
| 外部キーのインデックス(講師の指摘③) | 外部キーの列にはかならず作る | 5章 |
| 提案したときの在庫の情報(PR #13 ゆり①) | 商品名・期限・単位を割り当てに写して残す。「作った」で version がちがえば 409 で確かめ直す | 4-16 |
| 「作った」の1回目の返事(PR #13 ゆり②) | 減らしたあとの個数・version・単位・理由を記録し、同じキーの再送はこの記録から返す | 4-17 |
| 家族の区分に0〜2歳(11/15 夜) | 足す。ごはんは0人分 | 4-10c |
| ミルク・離乳食(11/15 夜) | 大分類に足し、在庫の数だけ出す | 4-6・4-10c |

### 11/18 に決まったこと(v0.2.4 に反映)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| ファミリーの上限 | 写真 月100回・レシピ提案 月90回(撮り放題をやめる) | 4-10b |
| お試しの1週間(v0.8 で2週間) | 写真は1日30回まで。表示は「お試し期間は写真を1日30回まで使えます」 | 4-1・4-2b・4-10d |
| 回数のもどる時 | 月の回数は日本時間の毎月1日、お試しの1日の回数は日本時間の0時。日割りなし | 4-2b・4-2c |
| のこり回数 | いまのプランの上限 − その月に数えた回数。プランを変えても同じ月の回数で計算 | 4-2b |
| のこり回数のお知らせ | 無料 3・1/ライト 6・3・1/ファミリー 20・10・3・1 回で、それぞれ月に1回。お試しは出さない。ふだんはプラン選択の画面に「今月の利用」(→ 11/18 夜に変更。下の表) | 4-2d・4-10b |
| レシピ提案の回数 | 今日のごはん・3日分とも、ちゃんと返せたら1回。AI のエラー・途中までしか作れなかったときは数えない(ゆり・えな) | 4-2c |
| 写真の予約の期限切れ | 確定するときも5分以内か確かめる。切れていたら確定せず回数も数えない。409 `PHOTO_RESERVATION_EXPIRED`、もう一度のときは新しく予約(えな・ゆり) | 4-2b |
| 集計の条件 | 写真の回数の集計に `is_counted = true` を明記(PR #36 えな・ゆり) | 4-2b |
| ORM・マイグレーション | SQLAlchemy +Alembic(11/16 に決定ずみ。「まだ決まっていないこと」から移した) | 1章 |

### 11/18 夜に決まったこと(v0.2.5 に反映。ひとみ・Discord と PR #36 のコメント)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| レシピ提案の回数 | 無料 月30(目安:1日1回)・ライト 月60(目安:1日2回)・ファミリー 月90(目安:1日3回) | 4-10b |
| お試しのレシピ | お試しの期間(v0.8 で2週間)もふつうのプランの回数(お試しで多くなるのは写真だけ) | 4-2c |
| お知らせの出し方 | のこり20・10・5回は小さく「のこり○回」、3・1回はポップアップ(月1回ずつ)、0回は「使い切りました。手入力はできます」+プランの案内 | 4-2d・4-10d |
| お知らせのしきい値 | 写真:無料 3・1/ライト 10・5・3・1/ファミリー 20・10・5・3・1。レシピ:無料 10・5・3・1/ライト・ファミリー 20・10・5・3・1 | 4-10b |

### 11/19 に決まったこと(v0.2.5 に反映。Discord ✅ と 11/19 MTG)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| ⑧ ID の型 | DB は `bigint`、API で返すときは文字列(全員 ✅) | 1章 |
| ⑨ `meal_slots`・`subcategory_source` | `meal_slots` は残して MVP では使わない。`subcategory_source` は MVP ではいらない(えな) | 4-5・4-11 |
| ⑩ レシピ提案の回数のくわしい所 | 処理の前に枠をとる・上限は 429 `RECIPE_LIMIT_EXCEEDED`・7食まで(`partial`)も1回・AI のエラーは数えない・1日の上限なし(ひとみ・ゆり・えな) | 4-2c・4-10d |
| 要件定義 v0.6(#47) | お試し中の写真は月の回数に数えない・写真も提案も処理の前に枠をとる | 4-2b・4-2c(同じ内容) |
| ⑦ レトルトの小分類(11/19 MTG) | ネットスーパーの分類を参考に、ひとみが 11/22 までに決める | 4-7(決まったら初期データを足す) |
| ⑥ 期限の表示がない物(11/19 MTG・仮案) | 期限は必須のまま。お米で精米時期だけわかるときは「食べきり目安:精米から約1か月」と出す案 | 11/21 MTG で決定(下の表) |

### 11/21 に決まったこと(v0.3 に反映。ひとみの決定と 11/21 MTG)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| 食材の分類(⑦ レトルトの小分類もふくむ) | 大分類10(レトルト・ルゥ/スープ・汁物/水・飲み物に変更)・小分類36。英語のコードはぱんの案 | 4-6・4-7 |
| お茶・飲み物 | 小分類に足す。水のめやす(1人1日3L)には入れない | 4-7 |
| ⑥ お米の期限 | 「精米から約1か月」と案内し、利用者が目安の日付を入力・確認する。`expiry_type = 'estimated'`、表示は「推奨される食べきり目安」。自動計算は MVP のあと(#62 えな・ゆり) | 4-5 |
| 今の在庫の分類の移しかえ | 新しい小分類のどれか決められない在庫(魚の缶詰・レトルト)は、小分類を未設定にして利用者に選び直してもらう(#62 えな・ゆり) | 4-7 |
| ガムなど | MVP の対象外 | 4-7 |
| プランの書き方 | 「目安:1日1回」の形にそろえる(PR #55 ゆり・ひとみ) | 4-10b・7章 |

### 11/28 に決まったこと(v0.4 に反映)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| 冷蔵品・冷凍野菜 | 分類に足す(ひとみの要望・まとめて1回で)。コードはぱんの案 | 4-6・4-7 |
| 在庫が 0 のときの期限 | 数量 0 なら期限なしで登録できる。数量 1 以上は必須。0 になっても期限は残す(ゆり・えな) | 4-5・6章 |
| 買い物リスト | 計算は API・結果を DB に保存・計算日時を持つ・利用者が再計算・お試し終了後は見るだけ(ゆりの案) | 4-18 |
| 備蓄のめやす | 仮の基準 v0.1(水1人1日3L・主食3食・主菜3食・副菜2食・そのまま1回、子ども0.8、0〜2歳は食べ物0・水1、切り上げ、3日/7日)。数字はマスター表で持つ(ひとみ) | 4-10c・4-10e |
| Stripe の値段 | `plans` に値段の ID と月の値段を持ち、変えるときは表だけ直す(ひとみ #40) | 4-10b |
| レシピの ID・注意書き | #33 の JSON の ID(`R017` の形)は seed 用の `recipes.code` に入れる。API・AI Agent で使う ID は `recipes.id` の数字を文字列にしたもの(PR #88 ゆり)。注意書きは `recipes.note` に持つ(ひとみ 11/28) | 4-11 |
| 苦手な物の候補のグループ | 候補をグループに分ける。`food_tags` にグループ、家族の苦手な物(自由入力)にも「どのグループで入れたか」を NULL 可で持つ(ひとみ #32 追加の相談) | 4-4・4-12a・4-12d |

### 11/29 に決まったこと(v0.5 に反映)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| 食事提案の保存 | 家庭・種類・モードごとに最新の1回分を、候補ぜんぶ残す(今まで決まっていた形のまま表にした) | 4-13・4-14 |
| 利用回数 | 提案1回で1回(作り直しもそのたびに1回)・日本時間の毎月1日にもどる・上限は `plans` に持つ(API設計 7-7 と同じ) | 4-2c・4-10b |
| 「作った」の記録 | どの提案から(`meal_plan_item_id`)に加えて、何人分作ったか(`cook_logs.servings`)も残す(ぱん) | 4-17 |
| 組めなかった枠の理由 | 3日分で組めなかった枠と理由を `meal_plan_unfilled_slots` に残す(PR #95 ゆり①) | 4-14b |
| 再送のときの suggestion_id | `cook_logs.suggestion_id` に写して残し、そこから返す(PR #95 ゆり②) | 4-17 |
| 候補が0件のときの回数 | 数えない。予約を解放する(ゆり 11/29・PR #95 で反映を依頼) | 4-2c |
| ひな形の目印 | `item_templates.code`(UNIQUE)を足し、seed はコードで上書きする(ひとみの相談②・ぱん) | 4-10 |
| 家族の表【v0.6】 | `family_members`・`member_dislikes`・`meal_plan_alternative_members` を 0010 で作る(ひとみの依頼①) | 4-3・4-4・4-15 |
| 苦手な物の決まり【v0.6】 | 味付けは候補から選ぶだけ(`tag_code` 必須)・グループは食材だけ・名前は空白だけにしない(ひとみ PR #99 に合わせた) | 4-4 |

### 11/30 に決まったこと(v0.7 に反映)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| 体調別の目じるし(FR-015) | 在庫に自由な「#タグ」を付ける形にする。一度使ったタグは候補に出す・在庫一覧でタグでしぼる(ひとみの案・ぱん) | 4-5b・4-5c |
| タグと食事提案・期限 | タグは見ない(提案からはずさない・期限の表示も今のまま) | 4-5c |
| 有料の確認 | 「タグでしぼれるのは有料」は、決済とつなぐときに API で足す(→ v1.2 で「付ける・外すのだけ有料」に変更) | 4-5c |
| Stripe の通知の記録【v0.8】 | 通知 ID(UNIQUE)・種類・受けとった日時・処理した日時を持つ表をぱんが作る(0012) | 4-10f |

### 12/2 までに決まったこと(v0.8 に反映)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| 作り方に電子レンジ | `cooking_method` に `電子レンジ` を足す(ひとみ #118 のお願い) | 4-11 |
| お試しの日数 | 2週間(14日)。`app_settings.trial_days` を 14 にした(要件定義 v0.8・ゆり #84) | 4-1・4-10d |
| ライトの値段 | 月300円(11/30 MTG の料金・ひとみ #123 のお願い) | 4-10b |
| ファミリーの値段 | 月500円(12/4 ひとみのお願い。0013) | 4-10b |
| 買い物リストのわからない理由 | 1つのグループに複数の理由を残す。小分類が入っていない在庫を ID で残して、再表示のときもどの在庫かを出す(ゆり #84 ②・#123 のコメント) | 4-18 |

### 12/5 に決まったこと(v1.1 に反映。ゆりの #138 の相談)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| 提案したときの計算の写し | `meal_plan_items.calculation_snapshot`(jsonb)。画面に出すだけ・家族は ID だけ・個数と version は列のまま(0015) | 4-14 |
| 3日分で続けて作るとき | `meal_plan_stock_uses.expected_stock_version` を足し、同じ計画の中の「作った」では進める。今日のごはんは進めない(0015) | 4-16 |
| 3日分の調理順 | 自由 | 4-16 |

### 12/5 夜に決まったこと(v1.2 に反映。用途タグ)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| 用途タグの有料の範囲 | タグを付ける・外すのだけ有料。見る・しぼりこむのは無料(お試しが終わっても付いているタグは見える)(ひとみ・ゆり・ぱん) | 4-5c |
| #タグの数の上限 | 1つの在庫に5つまで・1家庭50こまで(API でチェック・#160) | 4-5b |

### 12/6 に決まったこと(v1.3 に反映。ゆりの #138)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| 同じ1食をもう一度「作った」にできるか | できない(もう一度作るときは新しく提案する)。API で 409 `SUGGESTION_ALREADY_COOKED`。`cook_logs` に UNIQUE(`household_id`, `suggestion_id`)は入れない(#138 で API が止めている) | 4-17 |

### 12/10 までに決まったこと(v1.4 に反映。最近の PR・12/7 MTG)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| ほかの家庭のデータ | ない物と同じ 404 で隠す。403 は有料機能などの権限エラーだけ(API設計 v0.3.8・セキュリティ設計) | 1章・6章 |
| 大袋の新規「なくなった」 | API は新規でも受け付ける(期限なしも OK)。画面は新規では出さない(12/7 MTG・#193) | 4-5 |
| 残量 `full` の表示名 | 「未開封・たっぷり」(#193。値は変えない) | 4-5 |
| 個の使い方 | 缶・本・パックと同じく整数に切り上げる(#184) | 4-16 |
| 調理時間の上限 | `cook_minutes <= cooking_time_minutes` でしぼる。NULL はしぼらない(#183) | 4-1 |
| 3日分・今日のごはんの人数の表示 | 写しの家族 ID を提案したときの年齢区分で数え、返すときだけ出す。DB の変更なし(#195・#210)。v1.8 で下の「保存した献立・レシピ詳細の人数」に置きかわった | 4-14 |
| レシピ検索キャッシュ | `app_settings.recipe_master_generation` で世代を持ち、レシピを直したら同じトランザクションで +1(#187) | 4-10d |
| アルファ米の調理時間 | もどす待ち時間は `cook_minutes` に入れない(#190) | 4-11 |
| お試しの写真の回数の表示 | `app_settings.trial_daily_photo_limit` を API からもらって出す(#164) | 4-10d |
| 期限なしの在庫の登録 | 数量 0・大袋の「なくなった」で期限なしを API が受け付ける(#91・#131) | 4-5 |
| 買い物リストの保存・再計算 | 家庭・日数ごとに最新1つ・再計算は利用者が押す・お試しが終わっても保存済みは見られる(API設計 §7-9・#94) | 4-18 |
| 処理中の枠(レシピ)のエラーコード | `RECIPE_SLOT_BUSY`・`RECIPE_RESERVATION_EXPIRED`(API設計 v0.3.8 §7-7・§10) | 4-2c |
| 単位・保管場所の一覧 | マイグレーション 0002 で入れた形のまま(単位:缶・袋・個・本・パック・箱・食/保管場所:キッチン・パントリー・押し入れ・玄関・冷蔵庫・冷凍庫・その他) | 4-8・4-9 |

### 12/14 までに決まったこと(v1.5 に反映。最近の PR・ゆりの相談)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| お試しの期間 | 登録した日の翌日から14日間・最後の日の 23:59(日本時間)まで。登録した日はおまけ。のこりの日数は日付の差(最後の日は 0)。`trial_days` が 0 ならお試しなし(#212・API設計 §8-2) | 4-1・4-10d |
| タグが null の代わりの関係 | `recipe_alternatives.dislike_tag_code` が null の行は、食事提案では使わない(#223・API設計 §7-2) | 4-12c |
| 袋・食の使い方 | 缶・本・パック・個と同じく整数に切り上げる(#224) | 4-16 |
| 牛乳・豆乳の代用 | 同じ小分類なので、意図しない代用の割り当てが起きることがある。**既知の制約**で、今は直さない(#227・API設計 §7-2) | 4-7 |
| アルファ米の代用 | 白米・五目ご飯・わかめご飯など、種類や味付けの異なるアルファ米を同じ小分類で管理しているため、意図しない代用割当が起きることがある。**既知の制約**(12/13 ゆりの相談) | 4-7 |

### 12/16 までに決まったこと(v1.6 に反映。最近の PR)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| 解約の予約 | `households.cancel_at_period_end`(boolean・NOT NULL・初期値 false)で持つ。期間の終わりまでは有料のまま使える(0016・#251・#40) | 4-1 |
| 同じ代わりのレシピ | 新しい提案では1行にまとめ、人数を足す。使う量は変わらない(#241) | 4-15 |


### 12/17 までに決まったこと(v1.7 に反映。最近の PR)

| 内容 | 決定 | 反映したところ |
| --- | --- | --- |
| のこり回数のお知らせ | 写真で登録はいつも「のこり〇回」(お試し中は「今日のこり」)、今日のごはん・災害時のメニューはのこりが上限の10分の1以下のときだけ。ポップアップは今後の改善(#41・#256・12/16 全員 ✅) | 4-2d |
| 保存した献立・レシピ詳細の人数【v1.8】 | 写し(`calculation_snapshot`)の `schema_version` 2 に、提案したときの年齢区分別の人数を主料理・代わりのレシピごとに入れ、そのまま返す。前の写し(v1・NULL)は人数だけ null。表は変えない(#263。v1.4 では「まだ決まっていないこと」) | 4-14 |

### まだ決まっていないこと

> それを使う実装が始まる前までに決める。【未決定】のままでも、この設計書はマージしてよい。

| 内容 | いまの案 | だれと | いつまでに |
| --- | --- | --- | --- |
| 提案・「作った」の記録をいつまで残すか【v0.5】 | 提案は家庭・種類・モードごとに最新1つ。「作った」は消さない(API設計 7-6「実装担当が決める」) | ゆり | 食事提案の API(#20)を作るとき |
| `food_tags` の中身 | レシピのタグといっしょに用意 | ひとみ(#33) | レシピのデータ(#33)を入れるとき |
| 処理中の枠を何分で戻すか | 5分の案(`app_settings` に持つ) | えな(写真API #22)・ゆり | 写真 API で試したあと(数字を1つ変えるだけ) |
| 家庭を消すときの Firebase 側 | — | ひとみ(認証) | 退会の機能を作るとき |
| 小分類とグループの対応【v0.4】 | 4-7 の表のいちばん右の列(案) | ゆり・ひとみ | 買い物リストの API を作るとき(UPDATE だけで直せる) |
| 在庫の数を「食」「回」にする数え方【v0.4】 | 1個=1食(1回)は暫定。水は ml にそろえる(`content_amount`×個数)。大袋の「なくなった」は 0、それ以外の換算できない残りは「わからない」(PR #88 ゆり) | ゆり(API) | 買い物リストの API を作るとき |
| 冷蔵品・冷凍品を買い物リストに数えるか【v0.4】 | 4-7 の案では数える。1小分類=1グループ・マスターで変える形はゆりも賛成 | ひとみ・ゆり | 要件定義の基準が決まるとき(UPDATE だけで直せる) |
| 調理時間の選択肢を増やすか【v1.4】 | 今は 10/20/30 分。増やすなら `households` の CHECK を変えるマイグレーションがいる(12/7 MTG) | チーム | 12/10 のあと |
| 同じ小分類の中の代用をなくすか【v1.5】 | 今は分けない(既知の制約)。牛乳・豆乳や、種類・味付けの異なるアルファ米を分けるなら、`subcategories` に行を足すマイグレーションと、今の在庫の移しかえがいる(API設計 §11-1) | ゆり・ぱん(DB) | 発表(12/17)のあと |
