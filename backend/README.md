# Backend

ローリングストックアプリのバックエンド（FastAPI）です。

通常起動の `main.py` は、**接続確認用の `/health`、家庭初期化・取得、在庫POST・GET・PATCH・DELETE、登録用選択肢GET・ひな形GET**を提供します。家庭・在庫・選択肢・ひな形ルーターと共通エラー・CORSを登録しています。在庫CRUDは共通認証から家庭IDを取得してDBへ接続します。写真候補のルーターも登録し、認証済みUIDから家庭を解決します。公開APIの仕様は [API設計](../docs/API設計.md) を参照してください。

- アプリ全体の起動方法：[ルートREADME](../README.md#開発の始め方)
- Docker Composeの構成・開発ルール：[AGENTS.md](../AGENTS.md)
- ブランチ・PRの運用：[運用設計](../docs/運用設計.md)

## 技術スタック

| 項目 | 現在の構成 |
| --- | --- |
| 言語 | Python 3.12（Dockerイメージ `python:3.12-slim`） |
| Webフレームワーク | FastAPI |
| ASGIサーバー | Uvicorn |
| データベース | PostgreSQL 17（`psycopg`で接続） |
| キャッシュ | Redis 8.2（`redis` Pythonクライアントで接続） |
| 依存関係管理 | `requirements.txt` / `pip` |
| 開発環境 | Docker Compose |

現在の `requirements.txt` では各Pythonパッケージのバージョンを固定していません。上記は**現在のDocker環境で使用している構成・バージョン**であり、正式な技術選定の確定を示すものではありません。技術・API・DB設計には未確定事項が含まれるため、[技術選定](../docs/技術選定.md)・[API設計](../docs/API設計.md)・[DB設計](../docs/DB設計.md) を参照してください。

## 起動方法

### Docker Composeで起動（推奨）

**前提：** Docker Desktopが起動し、ルートの `.env.example` を `.env` にコピーして `POSTGRES_PASSWORD` を設定済みであること。リポジトリの**ルートディレクトリ**から実行します。

```bash
# バックエンドと依存サービス（PostgreSQL・Redis）を起動
docker compose up -d --build --wait backend

# 状態を確認
docker compose ps

# バックエンドの接続確認
curl -i http://localhost:8000/health
```

`compose.yaml` の `depends_on` により、PostgreSQL・Redisがhealthyになってからバックエンドを起動します。`--wait` はバックエンド自身のhealthcheckが `healthy` になるまで待機します。`docker compose ps` で `backend`・`postgres`・`redis` が `healthy` であることを確認してください。バックエンドはPCの `http://localhost:8000` で利用できます。

正常な場合（HTTP 200）：

```json
{
  "status": "ok",
  "postgres": "ok",
  "redis": "ok"
}
```

PostgreSQLまたはRedisへの接続に失敗した場合は、HTTP **503** を返します。`status` は `error` になり、接続失敗したサービスが `error` になります。

```bash
# バックエンドのログを確認
docker compose logs -f backend

# 作業終了後、必要に応じて停止（DBのデータは保持）
docker compose stop backend
```

全サービスを停止する場合はルートREADMEの手順を参照してください。`docker compose down -v` はDBデータを削除するため、通常の作業では実行しないでください。

### PC上で直接起動する場合

現在の `compose.yaml` は**PostgreSQLとRedisのポートをPC側に公開していません**。そのため、バックエンドだけをMacやWindowsで直接起動しても、Compose内の `postgres`・`redis` にそのまま接続することはできません。

直接起動を行う場合は、Python 3.12、依存パッケージの導入に加え、PCから到達可能なPostgreSQL・Redisの接続先を別途用意し、`DATABASE_URL`・`REDIS_URL` を設定する必要があります。現時点で動作確認済みの標準手順は、上記Docker Composeによる起動です。

### ログ設定を含む直接起動

`backend/`から`python run_server.py`で起動します。Dockerも同じ入口を使い、Uvicornとアプリのログ設定を読み込みます。`uvicorn main:app`の直接起動ではこの設定を通りません。

- `LOG_ENV=development`：アプリのDEBUG以上。
- `LOG_ENV=production`、未設定・空：INFO以上。不正値もINFOへ戻し、設定値を含めない固定WARNを出します。
- 両方で固定WARN／ERRORを維持します。第三者ライブラリを一律DEBUGにはしません。
- アクセスログはメソッド・HTTPステータスのみ。URL・クエリ・IPは出しません。Uvicornの未捕捉例外と依存ライブラリの原文は固定情報へ限定します。例外型・固定errno名、既知のサーバー固定警告は残します。既存アプリの固定文・JSONは再構成しません。

`LOG_ENV`は`APP_ENV`（キャッシュ分離）・認証・外部AIの有効化とは独立です。値の変更後はプロセス／コンテナを再作成します。手順とFrontendの開発／本番相当起動は[環境変数の設定](../docs/環境変数の設定.md#log-environment)を参照してください。

## 環境変数

設定は [環境変数の設定](../docs/環境変数の設定.md) とルートの [.env.example](../.env.example) にまとめています。

- 初回はルートの `.env.example` を `.env` にコピーし、開発用の `POSTGRES_PASSWORD` を設定します。既存DBがある場合は、DB作成時の設定を使います。
- ComposeはDB接続URLを組み立て、`DATABASE_URL` としてバックエンドへ渡します。DB側にも同じ設定を渡します。
- `main.py` は必須の `DATABASE_URL`・`REDIS_URL` が未設定・空なら、設定名だけのエラーで起動を止めます。パスワード入りの既定値はありません。
- PCで直接起動する場合は、必要な環境変数を自分で設定します。ルートの `.env` をPythonが自動で読み込む仕組みではありません。
- Firebase・CORS・OpenRouterの設定もComposeから渡します。在庫・家庭・写真APIは共通Firebase認証でIDトークンを検証し、ブラウザーからの許可元は `CORS_ALLOW_ORIGINS` で制限します。実FirebaseログインにはFirebaseの環境設定とフロントエンドのトークン送信設定が必要です。写真読み取りAIを使う場合は `OPENROUTER_API_KEY` が必要です。
- `.env`・APIキー・秘密鍵はGitにコミットせず、Dockerイメージにも含めません。共有するのは値を持たない見本と、公開してよいローカル接続例だけです。実際の値をチャットやログに貼らないでください。
## データベース・Redis

- PostgreSQLとRedisはDocker Compose内のサービス名 `postgres`・`redis` で接続します。
- PostgreSQLはDockerのnamed volume `postgres_data` にデータを保持します。
- #44でplans・households・users、#54で在庫と分類・単位・保管場所・ひな形のモデルを追加済みです。表と初期マスターの作成は `docker compose exec backend alembic upgrade head` で明示的に行います（起動時の自動実行ではありません）。在庫のマイグレーションは `0002_stock_items` です。ひな形の食品データは別途用意します。
- DBテーブル・制約の設計は [DB設計](../docs/DB設計.md) を参照してください。

### レシピ検索キャッシュ（Issue #21）

`scoped_search` は、認証済み家庭・DB上の利用可能在庫分類・調理モード・家庭の調理時間上限に対応する**内部レシピ検索結果だけ**を Redis に保存します。TTL は300秒です。キャッシュに在庫数量・期限・家族情報・提案や保存データは含めず、それらは要求ごとに既存のBackend処理で取得・計算します。キャッシュヒットでも要求台帳への記録と既存の結果検証を行います。公開APIの入出力・認証・利用回数・家庭間分離・保存・在庫計算は変わりません。

- `scoped_search` を通るDB回帰テストは、標準の `unittest discover` とCIの両方で、テストごとに異なる `APP_ENV` を設定します。これにより、DB再作成後に同じ家庭ID・世代が再利用されても、前のテストのRedisキーを参照しません。専用Redis結合テストはケースごとの固有namespaceも使い、破棄可能な専用PostgreSQLの `TEST_DATABASE_URL` とRedisの `TEST_REDIS_URL` が両方ある場合だけ実行します。CIではRedis DB 1を使用します。
- キーは家庭ID・レシピマスター世代・検索条件（小分類集合・調理モード・時間上限）で分離します。名前空間は `APP_ENV`（未設定時 `local`）と、パスワードを除いたDB接続先のハッシュから作ります。環境ごとに異なる `APP_ENV` を設定してください。Redis接続先は既存の `REDIS_URL` を使い、別のRedisサービスや接続設定は追加しません。
- `app_settings` の `recipe_master_generation` は、初回の `seed.py` 実行で作られ、`upsert_recipes` のレシピ・材料・タグ・代替関係の更新と同じDBトランザクションで増加します。通常のseedはすべてを1つのトランザクションで処理します。更新失敗時は世代もレシピもロールバックされます。テーブル・カラムやマイグレーションの追加はありません。
- 世代が未登録・1未満など不正な場合はRedisを使わずDB検索します。検索時に世代を自動修復しません。Redis停止・タイムアウト・不正キャッシュもキャッシュミスとしてDB検索へフォールバックします。DB検索障害は空の成功結果にせず、従来どおりエラーとして扱います。正常な0件検索はキャッシュ可能です。
- `recipes`・`recipe_ingredients`・`recipe_tags`・`recipe_alternatives`・検索結果に含む `food_tags` を直接SQLや別の更新処理で変更する場合は、同じDBトランザクション内で世代を増やしてください。世代行が存在し、値が1〜2147483646であることを確認してからコミットします。更新行数が1以外、世代が不正、または上限の場合は変更をコミットせず、運用担当に確認してください。Alembicでレシピマスターを変更する場合も同じトランザクションで更新します。
- 直接SQL更新の形（マスター変更も同じトランザクション内で実行）：

  ```sql
  BEGIN;
  -- UPDATE recipes / recipe_ingredients / recipe_tags / recipe_alternatives / food_tags ...
  UPDATE app_settings
  SET value = value + 1, updated_at = now()
  WHERE key = 'recipe_master_generation' AND value BETWEEN 1 AND 2147483646;
  -- UPDATE 1 を確認してから COMMIT。0 行なら ROLLBACK し、原因を解消する。
  COMMIT;
  ```

- DB復元で世代が以前の値へ戻る場合や、運用中の世代行が予期せず欠落・破損した場合は、トラフィック再開前に `APP_ENV` をその環境専用の新しい値へ変更し、キャッシュ名前空間を切り替えてください。設定欠落のままの初回seedは世代を1で作りますが、既存キャッシュが残る復旧時に名前空間を再利用しないでください。整数上限に達した場合も、名前空間を切り替えた保守作業として世代を安全に再初期化してから再開します。共有Redis全体の `FLUSHDB` は行いません。

写真読み取りAPIは、DBの `categories` と `subcategories` から分類候補を取得します。実画像で試すには、分類テーブルを作成し、[DB設計の初期データ](../docs/DB設計.md)を投入してください。分類マスターを取得できない場合は HTTP 503（`SCAN_CATEGORIES_UNAVAILABLE`）を返します。

## APIと動作確認

| メソッド | パス | 概要 | 正常時 |
| --- | --- | --- | --- |
| `GET` | `/health` | PostgreSQL・Redisへの接続確認 | HTTP 200 |
| `POST` | `/v1/me/bootstrap` | 認証UIDの家庭・ユーザーを初期化（再送しても増やさない） | 初回201／既存200 |
| `GET` | `/v1/me` | 家庭・ユーザー・初期設定状態を取得 | 200（未初期化は404 `ACCOUNT_NOT_INITIALIZED`） |
| `POST` | `/v1/stocks` | 認証済み家庭への在庫登録 | HTTP 201 |
| `GET` | `/v1/stocks` | 家庭で絞った在庫一覧 | HTTP 200 |
| `GET` | `/v1/stocks/{id}` | 同一家庭の在庫詳細 | HTTP 200 |
| `POST` | `/v1/stocks/scan` | 写真から在庫の入力候補を作成 | HTTP 200 |

`/health` はどちらかの接続に失敗するとHTTP 503になります。

家庭・在庫・写真ルーターは`main.py`へ登録されています。認証済みFirebase IDトークンを`Authorization: Bearer <ID token>`で送り、初回は`POST /v1/me/bootstrap`で家庭を初期化してから在庫APIを使用します。共通の `core.errors.register_error_handlers` とCORSも同じアプリで一度だけ登録しています。

| メソッド | パス | 実装内容・正常時 |
| --- | --- | --- |
| `POST` | `/v1/stocks` | 共通登録スキーマの検証、マスター照合、認証済み家庭への保存。201 Stock |
| `GET` | `/v1/stocks` | 家庭で絞り、期限順に取得。200 `{"items": [...]}`。0個・大袋empty・期限切れも保持 |
| `GET` | `/v1/stocks/{id}` | 同じ家庭の在庫詳細。200 Stock。存在しない／他家庭は同じ404 |
| `PATCH` | `/v1/stocks/{id}` | 既存在庫と入力を合わせて検証し、versionを条件に更新。200 更新後Stock。版不一致は409 `STOCK_CONFLICT` |
| `DELETE` | `/v1/stocks/{id}` | 同じ家庭の在庫を物理削除。204・本文なし。不存在／他家庭／削除済みは404。version指定不要 |
| `GET` | `/v1/stock-options` | DBマスターの大分類・小分類・単位・保管場所を取得。200。Firebase認証必須・家庭初期化不要（PR #75で合意済み） |
| `GET` | `/v1/stock-templates` | DBの共通ひな形を取得。管理方式・分類コード・おすすめフラグ等を返す。200。Firebase認証必須・家庭初期化不要 |

- 在庫POST・一覧／詳細GET・PATCH・DELETEでは、Firebase IDトークンを既存の`get_current_user`で検証し、`SqlAccountRepository.find_by_uid`で家庭IDを取得します。家庭未初期化は404 `ACCOUNT_NOT_INITIALIZED`で、在庫APIでは家庭を自動作成しません。
- `/v1/stock-options`は共有マスター取得のため、PR #75で合意した方針としてFirebase認証だけを要求します。家庭の取得・初期化は行いません。DBの`name`を`label`へ、小分類の所属大分類を`major_code`へ変換し、各配列は`sort_order`・`id`順です。分類コード・件数を固定せず、マスター更新を反映します。
- 選択肢GETでも401 `UNAUTHORIZED`・503 `AUTH_SERVICE_UNAVAILABLE`・500 `INTERNAL_SERVER_ERROR`は共通仕様を使います。DB障害時に固定データや空配列へ置き換えず、内部情報を含まない共通500を返します。
- APIの分類・単位・場所のコードをDBマスターと照合し、外部キーIDへ変換します。小分類は指定された大分類に属する必要があります。
- 応答は既存の`StockResponse`・`StockListResponse`を使用し、DBの整数IDを文字列へ変換します。明示的な`expiry_type: null`も保存・再表示します。登録元の`input_method`と`template_id`もPOST・一覧GET・詳細GET・PATCHのStockへ常に含めます（下記参照）。
- PATCHは`expected_version`必須です。省略項目は維持し、許可項目の明示的nullはクリアします。count／bulk切替時は変更後の必須項目を送り、旧管理方式の項目はnullになります。数量0・大袋emptyへの更新は在庫を削除しません。
- **在庫0・期限なし（Issue #19、DB設計v0.4 §4-5）**：数量0・大袋`empty`では期限あり／なしの両方を許容します。数量1以上・大袋`full/half/low`では期限日と精度が必須です。期限なしのStock応答は`expires_on`・`expiry_precision`・`expiry_type`の3項目を省略せず`null`で返します。一覧は期限昇順・同一期限はID順で、期限なしは最後（NULL同士もID順）です。数量0・`empty`になっても既存の期限は自動で消しません。
- **ぱんさん・えなさんと合意済みの接続仕様（ユーザー共有の確認結果）**として、期限なしPOSTは3項目すべてを明示的に`null`で送ります。PATCHは省略なら保持、明示的クリアなら3項目すべてを`null`で送ります。期限なし在庫の再購入は日付・精度を同時に送り、期限種類は`null`のままでも構いません。通常の期限ありPOSTは従来どおり精度省略時`day`を維持します。この入力表現は合意済みで、DBの不変条件とは分けてスキーマ内に記載しています。API設計v0.3.5に残る旧期限必須条件との文書整合は別途必要です。
- 期限がある場合の月末日検証・`estimated`を維持し、日付を自動補完しません。期限のお知らせはアプリ内がMVP、外部通知がWANTですが、通知機能自体はこのPRの対象外です。期限なし・数量0・大袋`empty`の通知除外はIssue #19で合意済みと記録されていますが、通知処理は追加しません。DBモデル・マイグレーション0005は既存のものを利用し、画面・ひな形API・買い物リストは変更していません。画面の期限NULL表示との結合は未確認のため、実データへの利用前に画面担当との確認が必要です。
- 最新main `ec2c2ba`（DB設計v0.7・0011まで）を取り込み、既存の期限制約を維持しています。在庫タグの実装は変更せず、期限クリア・再購入でもタグの紐付けを保持する回帰テストを追加しています。
- 最新main取り込み後の検証（2026-12-01）：専用PostgreSQL 17・0011までのマイグレーションでBackend全492件成功（失敗0・スキップ0）、Ruff・差分チェック成功。Firebaseトークン検証はモックで、実Firebase・画面結合は未確認です。この検証はPR #93のマージ前に実施しました。
- 現行の在庫画面は期限を文字列として扱うため、期限NULLの型・ソート・表示との接続は画面担当の対応・結合確認が必要です。画面結合までは開発DBへ期限NULLの実データを投入しません。API設計v0.3.5に残る旧契約の文書更新はIssue #92の後続対応です。
- 数字以外の在庫ID（例：`/v1/stocks/abc`）は、既存のGETと同様にPATCH・DELETEでも422を返します。404への変更は未合意のため行っていません。
- ひな形の取得と在庫への登録は別操作です。取得結果をフォームで確認・修正し、共通POSTの登録経路・在庫0／期限NULLの条件に従って保存します。取得APIへ登録処理は追加しません。

### 在庫の登録経路（Issue #19・API設計§3-2）

- POSTの`input_method`は`manual`／`template`／`photo`。省略時は`manual`、明示的null・空文字・不正値・文字列以外は共通422です。
- `template_id`は`template`の場合だけ必須。それ以外では省略またはnullにします。違反時は422 `VALIDATION_ERROR`とし、`details[].field`を`input_method`または`template_id`に割り当てます。
- ひな形IDは半角数字の文字列、数値として1〜9223372036854775807。JSON数値・非数字・0・範囲外・不存在／削除済みIDは422です。IDから登録経路を推測せず、数値型から文字列への変換や不整合IDの破棄はしません。
- `template_id`をDBの`stock_items.item_template_id`へ保存します。ひな形の存在確認から登録確定まで参照行をKEY SHAREで保護します。ひな形の値を入力値に上書きせず、利用者の確認・修正後のフォームを保存します。
- Stock応答では`input_method`は非null、`template_id`は数字の文字列またはnull。ひな形削除時の`ON DELETE SET NULL`に従い、`input_method: "template"`・`template_id: null`を許容します。POSTの必須条件を読取り応答へ適用しません。
- PATCHでは両項目を変更できず、同値・明示的nullでも入力すると422です。保存時も更新対象から除外し、別Sessionでひな形が削除されても古いIDを復元しません。通常の編集・数量変更・再購入では登録元を保持します。
- 認証・家庭初期化・家庭間分離、期限NULL・estimated・version競合を維持します。URLの在庫IDが`abc`等の場合は従来どおり422で、不存在の数字IDの404や、POST本文の不正ひな形IDの422と区別します。
- 関連テストは`test_stock_create.py`・`test_stock_response.py`・`test_stocks.py`・`test_stocks_db.py`。DBテストは専用`TEST_DATABASE_URL`だけで実行してください。実Firebase・画面からの経路切替の結合は別途確認が必要です。DBモデル・seed・画面・用途タグの処理は変更しません。

### ひな形取得（Issue #19・PR #72）

`routers/stock_templates.py`を通常の`main.app`に登録しています。API設計v0.3.5 §4-2に従い、**Firebase認証必須・家庭初期化不要**で共通のひな形を返します。家庭固有のひな形は今回の対象外です。

- DBの大分類・小分類・単位IDをマスターのコードへ変換し、ひな形の`sort_order`・`id`順で返します。DBの整数IDは`template_id`の文字列になります。
- `quantity_type`はDBの`count`／`bulk`、`is_recommended`はPR #95で追加されたDBのbooleanをそのまま返します。おすすめの食品・分類数・コードを固定しません。seed用の`item_templates.code`はこのAPIの応答に追加しません。
- 各itemに`stockpile_group_code`・`stockpile_group_name`を必須キー・`string | null`として返します。`subcategories.stockpile_group_code`から`stockpile_groups`をLEFT JOINし、小分類なし・グループ未設定なら両方`null`です。分類の対応やグループ名は固定せず、マスター変更を次の取得へ反映します。「そのほか」の表示はフロント側の責務で、APIでは代わりのコード・名称を補完しません。表示順はグループ順へ変えず、従来のひな形`sort_order`・`id`順を維持します。
- 0件は200・`{"items": []}`。小分類・単位・内容量のNULLもキーを省略せず保持し、内容量はJSON数値で返します。管理方式・おすすめフラグは必須かつ非nullです。
- 未認証・不正／期限切れトークンは401 `UNAUTHORIZED`、認証サービス障害は503 `AUTH_SERVICE_UNAVAILABLE`です。DB取得失敗・分類の不整合は空配列や固定データに置き換えず、内部情報を含まない共通500 `INTERNAL_SERVER_ERROR`を返します。
- 本実装はPR #95の`is_recommended`列を利用します。検証用DBではマイグレーション0009まで適用しています。既存開発DBへのマイグレーション適用や、ひな形の食品データ・seedの作成は今回行っていません。
- `test_stock_templates.py`で形式・NULL・ID・内容量・DB障害の伝播、`test_stock_templates_http.py`で通常の`main.app`の認証・共通エラー・CORS、`test_stock_templates_db.py`で専用PostgreSQLを使うHTTP取得・家庭未初期化・家庭のデータを変更／公開しないことを確認します。別Sessionでcommitしたフラグ・管理方式等の変更が次のHTTP要求に反映されることも検証します。
- Firebaseトークンの検証はモックです。正式ひな形データ（Issue #42）、実Firebase／Emulator、画面との結合は未確認です。`is_recommended`のAPI設計書への追記は後続の文書更新対象です。
- Issue #92への反映事項：API設計§4-2の応答例・項目表にグループ2項目（必須キー・nullable）とDBとの対応、両方nullの条件、フロント側の「そのほか」表示の責務を追記する。`is_recommended`と#72マージ済み・HTTP接続済みの状況も照合する。本変更ではAPI設計書を編集せず、#110の正式seedも取り込んでいません。
- 備蓄グループ追加の検証（2026-12-01、main `3fb9dc2`基準）：専用PostgreSQL 17でひな形関連38件・Backend全530件成功（失敗0・スキップ0）、Ruff・差分チェック成功。テスト用データでグループあり／未設定／小分類なし、別Sessionでcommitした名称・所属・所属解除の次回HTTP反映、OpenAPIの必須・nullableを確認しました。正式seed #110・実Firebase／Emulator・画面結合は未確認です。この検証はPR #93のマージ前に実施しました。

レスポンス例（説明用データ。正式ひな形ではありません）：

```json
{
  "items": [
    {
      "template_id": "501",
      "name": "食品A",
      "category_major_code": "staple",
      "category_minor_code": "dried_noodles",
      "stockpile_group_code": "staple",
      "stockpile_group_name": "主食",
      "quantity_type": "count",
      "is_recommended": true,
      "unit_code": "bag",
      "content_amount": 70.25,
      "content_unit": "g"
    }
  ]
}
```

関連テスト（リポジトリルートから。実DB確認には破棄可能な専用`TEST_DATABASE_URL`を指定）：

```bash
python -m unittest discover -s backend/tests -t backend -p 'test_stock_templates*.py' -v
```

写真APIの認証境界は `services/photo_scan_access.py` の `require_scan_household` です。共通の `core.auth.get_current_user` でIDトークンを検証し、検証されたUIDからDB上の家庭IDを取得します。クライアントの家庭IDは使いません。未認証・不正トークンは401 `UNAUTHORIZED`、Firebase認証基盤の障害は503 `AUTH_SERVICE_UNAVAILABLE`、家庭未登録は404 `ACCOUNT_NOT_INITIALIZED` です。家庭検索のDB障害は500 `INTERNAL_SERVER_ERROR` を共通JSON形式で返し、DB内部情報は含めません。分類マスターを取得できない場合は503 `SCAN_CATEGORIES_UNAVAILABLE` です。

写真APIはJPEG・MPO・HEIC/HEIF・PNG・WebP・GIFの静止画（各20 MiB・6000万画素まで）を受け付けます。実データから形式を判定し、HEIC/HEIFはPillowとpillow-heif（libheif）で向きを反映してJPEGへ変換します。MPOは主画像だけを向き補正してJPEGへ変換します。写真の順番に役割はなく、`front_image` と `back_image` は既存のAPI項目名です。`front_rotation`・`back_rotation` は向き情報の反映後に適用する時計回りの角度（`0`、`90`、`180`、`270`）です。`back_rotation` を省略したときは従来の `rotate_back=true` を90°として扱います。縮小はせず、向き補正や回転が不要なJPEGなどは元のバイト列を保ちます。画像を開けない場合は422を返し、AIには送りません。 各写真の元画像と4方向の縮小補助画像を1回のAIリクエストにまとめます。画像部分の入力サイズは増えます。 AI回答の内部転記欄から商品名と期限ラベルを取得します。期限種類は対応する明示ラベルから決め、製造日を期限候補に使いません。読めない名前や種類は空欄と要確認を返し、内部転記欄はAPIレスポンスに含めません。

DockerのPython 3.12 slimでは、Pillowとpillow-heifのLinux wheelを使います。wheelには必要なネイティブライブラリが含まれるため、Dockerfileでaptパッケージを追加する必要はありません。依存更新をローカルComposeに反映するにはバックエンドを再ビルドしてください。 pillow-heifのソースはBSD-3-Clauseです。wheelにはLGPLのlibheif・libde265とGPLv2のx265が含まれます。イメージを配布するときは[同梱ライブラリのライセンス](https://github.com/bigcat88/pillow_heif/blob/v1.8.1/LICENSES_bundled.txt)を確認してください。

FastAPIが提供する開発用ドキュメント：

- Swagger UI：<http://localhost:8000/docs>
- OpenAPI JSON：<http://localhost:8000/openapi.json>

※ `/health`・家庭初期化POST・家庭GET・在庫POST・一覧GET・詳細GET・PATCH・DELETE・選択肢GET・ひな形GETが表示されます。今後実装するAPIの一覧やJSON仕様は [API設計](../docs/API設計.md) を参照してください。

認証情報を渡さずにルートと共通エラーの接続を確認する例（期待値：HTTP 401／`UNAUTHORIZED`）：

```bash
curl -i http://localhost:8000/v1/stocks
```

## 主な確認コマンド

以下はリポジトリの**ルートディレクトリ**から実行します。

| コマンド | 用途 |
| --- | --- |
| `docker compose up -d --build --wait backend` | バックエンド・依存サービスの起動／再ビルド・healthcheckの待機 |
| `docker compose ps` | サービスの状態確認 |
| `docker compose logs -f backend` | バックエンドログの確認 |
| `curl -i http://localhost:8000/health` | 接続確認APIの実行 |
| `docker compose stop backend` | バックエンドだけ停止 |

**テストについて：** 標準ライブラリの`unittest`を使用します。在庫スキーマ、モックによる在庫CRUDのHTTP契約、実PostgreSQLへの保存・再取得・家庭間分離・マスター照合のテストがあります。DBテストはテスト専用の `TEST_DATABASE_URL` を指定したときだけ実行します。Python 3.12で `pip install -r backend/requirements-test.txt` を実行してから、リポジトリのルートで実行します。`TEST_DATABASE_URL`を設定しなければDBテストはスキップし、DB・Redis・APIキーなしで実行できます。

- DBテストは、テスト専用の `TEST_DATABASE_URL` を指定した場合だけ実行します。表を作り直すため、既存の開発DBを指定しないでください。
- `main.py` を読み込むAPIテストには、テスト用の `DATABASE_URL`・`REDIS_URL` の設定も必要です。
- Python 3.12で `pip install -r backend/requirements-test.txt` を実行してから、以下のコマンドで実行します。
```bash
python -m unittest discover -s backend/tests -t backend -v
```

在庫APIのHTTP契約だけを確認する場合：

```bash
python -m unittest discover -s backend/tests -t backend -p test_stocks.py -v
```

実DBテストでは、破棄可能な専用PostgreSQLの接続先を`TEST_DATABASE_URL`に指定して、同じ全体テストを実行します。**既存のマイグレーションテストはDB内の表を作り直すため、開発・本番DBのURLを指定しないでください。** `test_stocks_db.py`では既存マイグレーションを適用し、HTTP経由の登録・更新・削除・別リクエストでの再取得を確認します。同じ在庫versionを読んだ2つの独立DBセッションで同時更新し、1件だけ成功して他方が409になることも検証します。通常ケースではFirebaseトークン検証のみをモックし、障害テストではcommit失敗を注入してロールバックも確認します。`test_main.py`では実際の`main.app`を使い、家庭初期化・取得から在庫保存・再取得・更新・削除までの実DB接続と、共通エラー・CORS・既存healthを確認します。実エミュレーター・ブラウザとの結合、PR #30統合後の写真APIの動作は別途確認が必要です。

`-t backend` は `backend/` をimportの基準にする指定です。テストは `from schemas.stock import StockCreateRequest` で読み込みます。`tests/__init__.py` を置き、`unittest` がこの基準からテストを発見できるようにしています。

選択肢のテストは`test_stock_options*.py`にあります。通常の`main.app`で200・401・503・安全な500・CORSを確認します。専用DBでは実マスター取得、追加・改名・所属変更・表示順、家庭初期化前の取得、異なる家庭への共有データ返却、家庭や在庫を作成・更新しないことを確認します。Firebaseのトークン検証はモックで、実エミュレーター・画面との結合および未マージPR #62のマイグレーション適用後の確認は別途必要です。

Docker内で `backend/` 直下のソースが `/app` に配置されている場合は、`/app` から次を実行します。

```bash
python -m unittest discover -s tests -t . -v
```

**Dockerでのテスト（ホスト側のPython不要）：**

```bash
docker build --target test -t rolling-stock-backend-test backend
docker run --rm rolling-stock-backend-test
```

通常ビルドは最終の `runtime` ステージを使い、`COPY . .` でバックエンド全体を `/app` へ配置します。`core/`・`models/`・`database.py`・`alembic/`・`alembic.ini` がマージされれば、追加のbind mountなしで同じ配置になります。ソース・テストファイルは両ステージに入り、APIテスト用のHTTPクライアントなどテスト専用依存は `test` ステージだけでインストールします。`/app` を基準とした `from schemas...` / `from services...` を使用し、`from backend...` は使用しません。

`.dockerignore` では `.env`・`.env.*`、秘密鍵の代表的なファイル名、キャッシュ・ログ等を除外し、変数名の例として `.env.example` だけを許可しています。秘密情報はファイル名に関係なくビルド対象へ置かないでください。認証・DBの追加パッケージは、各PRの `requirements.txt` 更新も必要です。ファイルをコピーするだけでは依存パッケージの導入や認証の接続は完了しません。

分類・単位・場所コードのDBマスター照合は`services/stock_service.py`で行います。内容量は既存スキーマで、DBの `numeric(8,2)` に合わせて「0より大きく999999.99以下・小数2桁まで」を検証します。小数3桁以上は丸めずに拒否し、不明な内容量は単位とともに `null` とします。商品名・自由入力分類名は空白だけの入力を拒否し、文字を含む入力の前後の空白は保持します。`/health`の接続確認と、業務ルーターのテストは別の確認です。`pytest`等の追加テストツールは導入していません。

## 備蓄の買い物リスト（Issue #84）

`routers/shopping_lists.py`を通常の`main.app`へ登録しています。既存のFirebase認証で検証したUIDから家庭を特定し、クライアント指定の家庭ID・リストIDを認可の根拠にしません。DB設計v1.1までの既存モデル・マイグレーションを使用します。

| API | 入力・役割 |
| --- | --- |
| `GET /v1/shopping-lists?days=3` | 日数は3／7、省略時3。保存済み結果のみ取得し、再計算しない |
| `POST /v1/shopping-lists` | `{"days":3}`。日数は必須のJSON整数3／7。家庭・日数ごとの最新結果を計算・保存 |

GET・POSTの公開JSONは[API設計§7-9](../docs/API設計.md#7-9-備蓄の買い物リスト)を参照してください。保存済みは`status: "saved"`、未作成は`status: "not_created"`です。数量不明は`stock_amount`・`shortage_amount`をnull、理由を`stock_unknown_reasons`配列とします。既知の0・不足なし・空配列とは区別します。計算時の在庫件数は追加しません。

- `ShoppingListCalculationService`はDBの基準・年齢係数・小分類と備蓄グループの対応を読みます。既存の`meal_calculations.py`を再利用し、Decimal精度28桁を局所的に保持。必要量は切り上げ、在庫量は合算後に切り捨て、不足量は差の0下限です。基準や分類コードを固定しません。
- `ShoppingListService`は家庭別取得・在庫の選別／換算・公開認可・原子的な保存を担当します。原則1個＝1食／回、水は登録容量ml×個数。残量あり大袋・容量不明・単位不一致は推測せずnull＋理由を返します。水の目安は乳幼児を含む実人数にDB基準を掛け、調理水を二重加算しません。
- 期限はJST基準で当日を含め、期限切れを除外します。期限なしは既存DB制約に従い数量0／大袋emptyのみ許容し、分類可能なら既知の0です。冷蔵・冷凍もマスターに従います。小分類あり・グループ未設定は集計対象外です。
- 小分類未設定在庫は大分類で代用せず、分類可能分を部分計算・保存し、`unclassified_stocks`へ別返却します。関連IDは同じ家庭か保存時・取得時に検証し、削除済み在庫は返しません。名前は現在の在庫名です。
- 共通の`get_entitlement(...).paid_features_enabled`でPOSTを認可します。試用・有料利用不可時は403 `PAID_FEATURE_REQUIRED`。試用終了後の無料ユーザーも保存済みGETを利用でき、`can_recalculate`は現在の権限を返します。AIや食事提案の利用回数は消費しません。
- POSTはユーザー→家庭のロックで同時再計算を直列化し、取得した在庫行も共有ロックします。計算・親／明細／分類確認対象・日時更新は同一トランザクションで行い、失敗時は旧結果を保持します。GETも家庭の共有ロックで異なる計算回の親子が混ざることを防ぎます。全マスターの同一時点snapshotや変更後の自動再計算は保証しません。
- 共通401／404／422／500／503形式を利用します。DB例外・Session終了時の例外は定型500へ変換し、SQL・パラメータ・内部例外を返しません。POSTで家族が未入力なら409 `FAMILY_NOT_CONFIGURED`です。

**家族未入力・数値範囲**：家族未入力かつ保存済み結果がないGETは409 `FAMILY_NOT_CONFIGURED`を優先します。保存済みがあれば現在の家族が未入力でも閲覧でき、仮の0人分で補完しません。公開する必要量・在庫量・不足量は0〜9,007,199,254,740,991のJSON整数（量不明は従来どおりnull）に制限します。IDは文字列のままです。これらの方針は12/5の仕様確認で了承済みです。

**回答待ちの接続境界**：安全整数の上限超過時の最終HTTP・エラーコードは未確定です。現状は共通500 `INTERNAL_SERVER_ERROR`で安全に停止し、POSTは旧結果を保持します。上限値の丸め・文字列化や、計算結果の不備を入力422へ割り当てる変更は行いません。内部のDecimal計算とDB bigint範囲は維持し、保存済みの超過値もGETでそのまま公開・書き換えしません。超過時の最終エラー契約は正式利用前に確認が必要です。

関連テストはリポジトリルートから実行します。DBテストは破棄可能な専用PostgreSQLだけに`TEST_DATABASE_URL`を設定してください。

```bash
python -m unittest discover -s backend/tests -t backend -p 'test_shopping*.py' -v
```

Firebase認証の自動テストはモックです。画面は現在モックの`ShoppingListSource`を使用しており、実APIへの画面結合は未実施です。実装結果・テスト件数・レビュー状況はPR #94で管理します。

## 食事提案・Mastra内部接続（Issue #20・PR #93）

`services/meal_agent.py` の `MealAgentService.generate(current_user, kind=..., mode=...)` が、認証済みのサーバー処理から使う内部入口です。`current_user` は必ず既存の Firebase `get_current_user` で検証したものを渡し、公開JSONのUID／家庭IDから作らないでください。公開API・保存・利用回数・在庫割当は未接続です。公開JSON案は [接続ドラフト](docs/meal-api-contract-draft.md)、正式な設計書への反映はIssue #92で管理します。

- FastAPI → `POST http://mastra:4111/internal/v1/meal-proposals`。専用の `Authorization: Bearer` と、Backendが発行する期限付き `X-Meal-Context` を渡します。ブラウザのFirebaseトークンは転送しません。
- Mastra Tool → `POST http://backend:8000/internal/v1/recipes/search`。本文は厳密に `{}`、署名トークンを `Authorization: Bearer` に設定します。モデルは家庭・検索条件・URL・認証ヘッダーを指定できません。
- `core/meal_context.py` はBackendだけの鍵でHMAC-SHA256署名・バージョン／用途／期限を検証します。トークンには認証済みUID・家庭・モード・一意のrequest IDを束縛し、鍵はMastraへ渡しません。署名トークンは暗号化ではなく資格情報なので、ログ・モデル・画面へ出さないでください。
- `services/meal_agent_scope.py` の実行中台帳と照合し、DBでUIDの現在の家庭を再確認します。終了・失敗・中断後は未失効の署名でも拒否します。**現在のローカルComposeはBackend 1 worker前提**です。複数worker／複数インスタンスでは台帳共有が必要で、今回の実装のままでは別workerへのコールバックは401で拒否されます。
- DBの家庭条件により在庫を取得し、小分類がある正の数量／残量を検索へ渡します。数量0・emptyは使わず、賞味／消費期限切れは除外（JST・当日は可）。`estimated`の過日期限の採否・順位は未確定なので、この接続では独自に決定しません。大分類の補完、数量不足の割当、順位・上限の業務仕様は追加していません。
- 家族はリクエスト内の `m1` 等で参照します。呼び名・メール・UID・家庭ID・在庫名／在庫IDをモデル入力から除き、年齢区分・人数係数・苦手条件と在庫の分類・量・期限だけを渡します。Decimalは十進文字列、未知量はnullのままです。DBレシピは既存#90の材料・タグ・直接代替・note・group_codeを取得します。
- 元回答・整形結果・形式／内容保持の判定を別々に維持します。全文を囲むJSONコードフェンスだけをNode・Backendの同じ規則（ASCIIの空白・タブ・CR/LF）で解析時に外せますが、原文は書き換えません。説明文からの部分抽出、欠落の補完、IDや分量の補正は禁止です。Backendでも実際に返した取得ID・主候補・登録代替関係・対象者参照を再確認し、自動補正しません。これは数量・苦手・9食の成立を保証する業務採点ではありません。

### ローカルComposeでの接続

通常起動ではMastraは不要です。連携する場合は `meal-agent` profileでMastraを起動し、別途 `MEAL_AGENT_ENABLED=1` でBackendからの生成を有効にします。変数の割当と起動コマンドは [環境変数の設定](../docs/環境変数の設定.md#mastraとのローカル連携) を参照してください。Backendは1 workerで起動します（現行Dockerfileの既定）。複数workerにするには実行中台帳の共有が必要です。

内部エラーコード・`selections` のJSONはサービス間だけの契約で、公開APIのエラー／応答仕様を変更しません。HTTP本文は1MiB、検索／生成応答は8MiBまで、自動リトライ・リダイレクト・環境プロキシは使いません。

### 締切・中断と保証範囲

`MastraHttpClient.post_json` の既存同期APIは維持し、`post_json_async` は採用済みhttpx2を本番依存にも追加して、接続・本文全体を絶対時間で制限しキャンセル時に通信を閉じます。ソケットtimeoutだけの保証ではありません。Backendは開始時に単調時計の共通締切を作り、DB・通信・JSON解析・同期検証の前後で確認します。同期処理で締切を跨いだ場合も結果を成功として採用しません。Backend全体240秒、Mastraは2段階全体220秒、検索1回はBackend全体の残り時間と10秒の短い方です。将来の数量検証・保存も同じBackend全体期限内へ接続する必要があります。

MastraはHTTP切断・期限でAbortSignalを検索／両Agentへ渡し、中断を無視する生成の完了を待ち続けません。Backend側キャンセルは伝播し、台帳はfinallyで解放します。DBは専用Sessionの読取のみです。親リクエストと検索子処理で締切・キャンセル状態を共有し、所有するConnectionだけにSQL実行前後のガードを登録します。各SQLのtransaction-local制限は「残り時間と10秒の短い方」に更新し、期限超過・キャンセル検出後の後続アプリケーションSQL開始を防ぎます。検索HTTPの切断も監視して子処理へキャンセルを通知します。実行中SQL・接続確立・ネットワーク待ちをPythonから直ちに強制停止する保証ではありません。ドライバーが戻るまでスレッドが残り得ますが、後続SQLと結果採用は拒否し、Sessionのrollback／解放は実施します。既に提供側が処理したAI要求の取消・課金取消も保証しません。

内部検索は通常の `main.app` に登録済みですが、公開OpenAPIには載せません。無効時は503、署名／実行中スコープ不正は401、不正本文は422、検索期限は504、切断検出による中断は内部用499、DB障害は安全な共通500です。既存の `/health`・家庭・在庫APIはMastraの有効化／設定／稼働を起動条件にしません。

内部検索のDB障害は、Sessionの生成・検索・終了を含む境界で既存の `ApiException` に変換します。共通の500ハンドラーからUvicornへ例外が再送出される経路を避け、SQL・パラメータ・例外原文をログ／応答に含めません。ログを停止せず、固定文言 `Internal recipe search failed` と検索失敗の台帳記録を残します。Sessionの後始末は既存のcontext managerに任せ、認証・期限・キャンセルのエラー区分も維持します。`test_internal_recipe_errors.py` はログ有効の実Uvicorn・HTTPと合成DB例外、専用PostgreSQLの実ドライバー例外で非露出・rollback・接続返却を確認します。共通エラーハンドラー自体は変更していません。

ログ非露出対応後の検証（2026-12-01、main `3fb9dc2`取り込み済み）：専用PostgreSQL 17・モックモデルの実HTTP結合を含むBackend全591件、Node 22.22.0全46件成功（失敗0・スキップ0）。Ruff・Node構文・差分チェックも成功。実Gemma／OpenRouter・実Firebase・画面結合は未確認です。

### HTTP依存の再現性と結合条件

`requirements.txt`で、検証したPython 3.12の既定HTTP/1.1・asyncio経路を固定しています：httpx2/httpcore2 2.16.2、anyio 4.16.0、idna 3.20、truststore 0.10.5、h11 0.16.0、typing-extensions 4.16.0。`requirements-test.txt`は `-r requirements.txt` を再利用し、httpx2を別条件で重複指定しません。アプリ全体の完全なlockやオプションのHTTP/2等まで保証するものではなく、それらを変更する際は再検証が必要です。

HTTP依存の更新を反映するため、連携時はBackendとMastraを再ビルドします。live／ready、モックモデルを使う内部HTTP結合、実モデル疎通の順で確認できます。readyの200は設定形式と受付可否を示します。

### 検証

```bash
python -m unittest discover -s backend/tests -t backend -p 'test_meal*.py' -v
python -m unittest discover -s backend/tests -t backend -p test_mastra_client.py -v
```

DB関連には**破棄可能な専用PostgreSQLのみ**を `TEST_DATABASE_URL` に指定します。全体の既存DBテストはテーブル再作成・downgradeを行うため、開発DBを絶対に指定しないでください。追加DBテストは既存マイグレーション0011までを使用し、正式レシピシードは作成しません。

2026-12-01の修正前はBackend全505件・Node 44件が成功していましたが、全文コードフェンス・DB後続SQL・同期検証の期限超過は未検出でした。追加テストで修正前の失敗を確認し、修正後は全文フェンスの原文保持、共通締切・切断／キャンセル、SQL制限の減少、期限超過結果の不採用を確認します。専用PostgreSQL 17とモックモデルを使い、2家庭の並列HTTP生成・DB検索・JSON整形まで確認しました。Ruff・Node構文・差分チェック、npm startのlive／readyも成功しています。httpx2を本番依存へ追加したため、環境担当との結合時にはBackendイメージも再ビルドしてください。

3件修正直後の結果：**Backend全520件・Node 22.22.0全46件成功、失敗0・スキップ0**。Backendは固定依存で新規ビルドしたイメージを使用し、専用PostgreSQL 17とモックMastraで確認しました。`pip check`・Ruff・Node構文・差分チェックも成功。再ビルド後の通常起動では、Mastra無効で `/health` 200・在庫未認証401・内部検索503を確認しました。

| 回帰項目 | 修正前の再現 | 修正後 |
| --- | --- | --- |
| 全文コードフェンス | Node合格でもBackendで拒否 | 両側で同条件、原文を変更せず採用。部分抽出は拒否 |
| DBの後続SQL | 準備処理の期限超過後に5件が開始 | 後続開始なし。SQL制限は残り時間に合わせ減少し、rollback後に設定・ガードが残らない |
| 同期検証の期限超過 | Pythonで成功扱い、NodeでHTTP 200 | Pythonは期限エラー、Nodeは504。解析・検証・応答化後も判定 |

最新main `ec2c2ba`（PR #109・在庫タグDB／0011）取り込み後は、**Backend全534件・Node 46件成功、失敗0・スキップ0**です。在庫タグの追加で検索結果を変えず、タグ名をモデル入力へ混入させない回帰テストを追加しました。DBモデル・マイグレーションはmainの実装を利用し、このPR独自の変更はありません。

`TEST_MASTRA_URL` は任意のモックモデルHTTP結合テスト用です。`mastra/tests/internal-http-peer.mjs` をNode 22.22.0で起動し、Backendテストプロセスの18590番へ戻れる隔離ネットワークを使います。未指定時はこの結合テスト1件をスキップします。本番は `npm start` を使用し、このテスト専用peerを起動しないでください。

検証は [Mastra README](../mastra/README.md) のNodeテストと合わせ、実Mastra Agent／Tool・実HTTP・専用DB、モデルのみモックで確認します。実Gemma／OpenRouter、実Firebase、画面結合は未確認です。公開API・保存・利用回数・在庫割当・最終業務検証・正式データの検索品質も後続です。#86・#90・#95・#101はmain反映済みで再作成していません。#99家族APIなど未マージの実装は取り込んでいません。

## DBレシピ検索（Issue #20）

`schemas/recipe_search.py` と `services/recipe_search_service.py` は、既存のレシピ関連モデルを使う内部検索処理です。DB設計v0.4・マイグレーション0005（PR #88でmain反映済み）の適用を前提とします。公開API・Mastraの通信JSONを確定するものではなく、内部検索ルーター・Mastra Toolから利用します。公開API・保存・業務計算への接続はまだありません。

```python
from schemas.recipe_search import RecipeSearchCriteria
from services.recipe_search_service import RecipeSearchService

# db は呼出元が管理する既存のSQLAlchemy Session。
# 認証・家庭間分離を確認して利用可能な在庫を選別した後、その小分類コードを渡す。
result = RecipeSearchService(db).search(RecipeSearchCriteria(
    stock_subcategory_codes=usable_stock_subcategory_codes,
    mode="no_fire",
))
```

- `from_stock=true` の材料の小分類が1つでも一致する、`can_be_main_meal=true` のレシピを主候補として取得します。小分類不明を大分類で補完せず、分類コード・件数を固定しません。小分類コードの空リスト／一致なしは正常な空結果です。不正な型・空白コード・未対応の検索項目は入力検証エラーになります。
- `mode` は `normal`（追加の設備絞込みなし）／`no_fire`（火・電子レンジとも不使用）／`no_cooking_water`（調理水不使用）。調理方法の名称から別の制限を追加せず、調理時間・期限・数量・苦手タグによる除外や順位付けはこの処理で行いません。
- `candidate_ids` は検索条件を満たす主候補。`recipes` は主候補とその**直接の登録代替**の詳細を重複なく収録し、`alternative_relations` に元ID・代替ID・苦手タグコードを保持します。代替を再帰検索せず、主候補の条件を満たさない代替も登録情報として取得します。**取得済みと採用可能は別**で、代替の設備・在庫・主メニュー可否・対象者等の採用判断は後段に必要です。
- レシピIDは `str(recipes.id)`。`code` はシード用の別識別子です。主候補・レシピはDBの数値ID順、材料は材料ID順、タグは `sort_order`・コード順です。これは安定した列挙順で、期限優先の順位や上位件数の契約ではありません。後段の既存ID検証へは、実際の `result.recipes` のID集合を渡せます。
- 材料量（Decimal）・調理水量は登録人数 `servings` 分のまま返し、換算・不足量計算は行いません。材料量・単位・分類のNULLを保持し、推測で0や他の値に置き換えません。`from_stock=false` の調味料も名称・量・単位をそのまま保持します。内部HTTPではDecimalを十進文字列として返します。
- 主候補・直接代替とも `recipes.note` と、各タグの `food_tags.group_code` を取得・返却します。内部結果ではどちらも必須キー・NULL許容です。注意書きの空文字・改行・空白や、グループ未設定のNULLをそのまま保持します。グループコードは固定列挙せず、グループ一致による苦手の自動除外・代替選択は追加しません（既存の照合キーはタグコード）。
- 検索はSELECTのみで、家庭・在庫テーブルにアクセスせず、Sessionのcommit／rollback／autoflushを行いません。トランザクションの管理は呼出元の責務です。DB障害・取得データの検証エラーを空結果に変換せず、呼出元に伝えます。内部HTTPのエラー変換と家庭間分離は、上記の内部接続で扱います。
- 0005で数量0・大袋emptyの在庫は期限NULLを保持できますが、本検索の入力は小分類コードのみです。内部HTTPの呼出元は上記の在庫選別を行い、利用可能な小分類コードを渡します。本サービス単体では在庫の期限や残量を判定しません。在庫CRUDの期限NULL対応は#19の別作業です。

**検索中のマスター更新への対策（対応済み範囲）**。取得対象IDの消失の検出に加え、返却直前に、組み立てた主候補の `can_be_main_meal`、入力小分類と一致する `from_stock=true` の材料の有無、モードに対応する火・電子レンジ・調理水の条件を再検証します。1件でも条件を満たさなくなっていた場合は内部例外（`ValueError`）で検索全体を失敗させ、正常な空結果・部分結果への変換や自動再試行は行いません。直接代替は主候補条件の再検証対象にせず、採用可否の判断は後段に残します。既存の検索条件は変更せず、返却データ自身がその条件を満たすことを確認する対応です。

**後続対応：取得全体の一貫性**。候補判定・詳細・材料・タグは別SELECTのため、異なる時点のデータを組み合わせる可能性は残ります。上記の再検証は、材料・タグを含む取得全体が同じ時点のスナップショットであることや、再検証後もDBの最新状態と一致することまでは保証しません。取得全体の一貫性は呼出元のトランザクション管理と合わせて後続で整理します。今回、分離レベル・commit／rollbackの責務は変更していません。

対象テスト（リポジトリルートから）：

```bash
python -m unittest discover -s backend/tests -t backend -p 'test_recipe_search*.py' -v
```

`test_recipe_search.py` はDB不要の入力・NULL／Decimal・ID形式・障害伝播テストです。`test_recipe_search_db.py` は `TEST_DATABASE_URL` を設定した**破棄可能な専用PostgreSQLのみ**で実行し、既存マイグレーション0005までを適用します。テスト用レシピで一部一致、設備・主メニュー条件、全材料・タグ・直接代替、重複・循環参照、NULL、SELECTのみ、家庭在庫を変更・参照しないこと、別Sessionでcommitした更新の再取得を確認します。独立した2つのSessionで候補ID取得後に条件を変更・commitし、主候補条件の違反が例外になること、一部一致が残る変更・normalで許される設備変更・直接代替の条件変更は正常に返ることも確認します。0005の40分類（追加の卵・豆腐／納豆・乳製品・冷凍野菜を含む）、主候補／代替の注意書き・タググループ、期限NULL・数量0・empty在庫が存在する場合の検索への非干渉も確認します。正式シード（#33）の作成・投入は行いません。

未対応：正式データでの検索品質、検索順位・上限・調理時間条件・代替採用条件の最終契約、最終的な在庫選別・割当・数量／水量計算の接続、公開API・Redis（#21）。内部通信・認証・Agent Tool接続は上記PR #93の実装で追加。PR #86の人数換算はmain反映済みですが、本検索サービスからの呼出しはまだ接続していません。#88の反映は検索に必要な取得項目・テストに限り、買い物リスト・Stripe・在庫CRUDは変更しません。

## 食事提案の材料計算・仮の在庫割当（Issue #20）

`services/meal_stock_allocation.py`は、登録済みレシピと対象者の人数係数を受け取り、
既存の`meal_calculations.py`／`recipe_ingredient_scaling.py`で人数・材料必要量・調理水を計算します。
公開JSON・DB保存・在庫減算・Agent接続は行わない、内部用の計算処理です。

- `DishRequest`は1つの主料理または代替料理と、その料理を食べる人の係数のtupleです。
  `MealRequest.dishes`へ主料理・必要な代替料理をまとめます。呼出元が対象者の重複を防ぎ、
  苦手・設備条件・Toolの実取得IDを検証してください。年齢コードや係数をこの処理に固定しません。
- 在庫入力`AvailableStock`は、**認証済み家庭から取得し、利用可能であると確認した量**を渡します。
  小分類・単位・Decimal量・期限を含み、生のcount／bulk行とは別です。期限切れの除外、
  `estimated`等の採否、包装・内容量・大袋残量の換算は呼出元の責務／未確定事項として分離しています。
  確認できた数量0／bulkのemptyは0へ正規化できますが、それ以外の未換算量は`None`と理由を渡します。
- 小分類と単位が一致した量だけを、期限昇順・同日なら数値の在庫ID順で仮割当します。
  `calculate_today`は候補ごとに元の在庫から独立計算し、`calculate_plan`は入力された食事順に
  主料理・代替・同じ材料の使用量を累積します。入力モデル・在庫量は書き換えません。
- 結果は材料単位のDecimal量です。例えば必要4.4食・確認済み在庫3食なら仮割当3食、不足1.4食。
  端数も保持し、**0.8缶等の計算上の量を、減算する整数包装数とみなさない**でください。
  `meal_plan_stock_uses.quantity`への整数化や開封後の扱いはここで決めません。
- 材料量・単位・対応する在庫量が不明、単位不一致、正の在庫の期限順が不明なら、割当・不足は`None`と診断情報を返します。
  同じ小分類の先行割当が未確定なら、後続も`PRIOR_ALLOCATION_UNKNOWN`とし、未使用だったことにしません。
  既知の別小分類は計算できます。調味料（`from_stock=false`）は名称・必要量の不明を保持し、在庫割当・不足計算から除外します。
- `allocation_resolved`は在庫割当の計算が確定できたかのフラグで、**在庫不足なし／9食成立／公開API合格を意味しません**。
  `stock_usage_totals`は確定計算できた仮割当だけの合計です。全材料の診断・不足と合わせて確認してください。
  不足のある食の仮割当も集計しますが、その食を採用・差し替えする判断は呼出元が行います。
- 計算全体を暫定28桁・`ROUND_HALF_EVEN`の局所contextで囲み、呼出元の設定・flagsを変えません。
  循環小数の換算・合計はこの暫定精度の範囲です。追加の残量計算が不正確になるときは
  `ALLOCATION_PRECISION_UNKNOWN`としてその材料の仮割当を残さず、丸めて在庫を使ったことにしません。
  調理水はDecimalのまま合計し、実人数×3L×3日の備蓄目安へ再加算しません。

入力・結果のdataclassや診断コードは内部契約です。公開APIの状態・エラーコード・JSONを確定するものではありません。
API設計v0.3.6（PR #112）の計算原則に従い、未確定の換算・最終丸め・保存・在庫の利用条件を独自に補完しません。

関連テスト（リポジトリルート、DB不要）：

```sh
python -m unittest discover -s backend/tests -t backend -p 'test_meal_stock_allocation.py'
```

## レシピの材料量・調理水量の人数換算（Issue #20）

`services/recipe_ingredient_scaling.py` はDBに依存せず、**登録量 × 対象人数係数合計 ÷ 登録人数**で換算します。DB設計v0.4の `recipe_ingredients.amount`・`recipes.cooking_water_ml` は、どちらも `recipes.servings` 人分です。材料量はDecimalまたはNone、調理水量は非負の整数を受け取り、整数水量もDecimalへ変換して同じ換算式を使います。bool・浮動小数・文字列などへの暗黙の型変換は行いません。

人数集計・在庫総量・不足量・3日分の水の目安は既存の `services/meal_calculations.py`（#76）の責務です。#76は呼出元のDecimal設定を使うため、**呼出元で計算全体を局所コンテキストに入れる**前提です。グローバル設定は変更しません。

```python
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from services.meal_calculations import calculate_shortage, total_portions
from services.recipe_ingredient_scaling import scale_recipe_cooking_water_ml, scale_recipe_ingredient_amount

with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
    portions = total_portions([Decimal("1"), Decimal("1"), Decimal("0.8"),
                               Decimal("0.8"), Decimal("0.8"), Decimal("0")])
    required = scale_recipe_ingredient_amount(Decimal("200"), 2, portions)  # 440
    shortage = calculate_shortage(required, Decimal("300"))               # 140
    cooking_water = scale_recipe_cooking_water_ml(600, 2, portions)        # 1320 ml
    # 在庫量・累積使用量等を組み合わせるときも、このブロック内で計算する。
```

保証するのは、換算関数内の掛け算・割り算を暫定の有効数字28桁・`ROUND_HALF_EVEN`で計算し、呼出元の設定を変更しないことです。上記の使い方で、#76の集計・不足量計算にも同じ精度設定を適用できます。**計算全体のコンテキストを自動設定・強制する機能ではありません。** ブロック外の低い精度での演算、呼出前に失われた精度、循環小数や28桁を超える演算の正確性までは保証しません。将来の入力範囲・集計規模拡大時には再検証が必要です。

不明な材料量は対象人数0でもNoneを維持します。調理水のDB項目はNULL不可のため、Noneを受け取った場合は0に補完せず内部例外（`TypeError`）にします。換算途中で小数2桁や整数への丸めは行わず、端数のmlもDecimalのまま保持します。調理水は「実人数（乳幼児を含む）×3L×3日」の内訳であり、水の目安へ追加しません。表示・在庫減算時の最終丸め、単位・包装・大袋換算、DB・Agent・公開APIへの接続は後続対応です。買い物リスト保存時の整数化ルールを、この換算へ適用するものではありません。

テストは既存の `tests/test_recipe_ingredient_scaling.py` にまとめています（リポジトリルートから）：

```bash
python -m unittest discover -s backend/tests -t backend -p test_recipe_ingredient_scaling.py -v
```

## ディレクトリ構成

```text
backend/
├── main.py           # FastAPI app、health、家庭・在庫・写真ルーター、共通処理の登録
├── requirements.txt  # Python依存パッケージ
├── requirements-test.txt # testステージ専用の依存関係（正式採用は別途調整）
├── Dockerfile        # バックエンドコンテナの構築・起動
├── .dockerignore     # Dockerビルドから除外するファイル
├── schemas/stock.py  # 在庫の登録・PATCH・レスポンススキーマ（DB非依存）
├── routers/stocks.py # 在庫POST・GET・PATCH・DELETE。main.pyに登録済み
├── services/stock_service.py # 既存モデルでのマスター照合・保存・取得
├── services/         # 在庫・写真・認証の処理
├── tests/            # スキーマ・HTTP契約・写真・専用DBのunittest
└── README.md         # このドキュメント
```

## トラブルシューティング

| 症状 | 確認事項 |
| --- | --- |
| `localhost:8000` に接続できない | `docker compose ps` でバックエンドの状態を確認。`docker compose logs backend` でログを確認 |
| `/health` が503を返す | JSONの `postgres`・`redis` のどちらが `error` か確認し、該当サービスの状態を確認 |
| 変更した `main.py` が反映されない | 現在はソースコードをコンテナにマウントしていないため、`docker compose up -d --build --wait backend` で再ビルド |
| ローカル直接起動でDB接続できない | `postgres` はCompose内でのみ解決されるホスト名。PCから接続できるDB・Redisの接続先を準備し、環境変数を設定する |
| 8000番ポートが使われている | 既存プロセスを勝手に停止せず、[AGENTS.md](../AGENTS.md) のポート確認手順を参照 |

## 関連ドキュメント

- [ルートREADME](../README.md)
- [要件定義](../docs/要件定義.md)
- [技術選定](../docs/技術選定.md)
- [API設計](../docs/API設計.md)
- [DB設計](../docs/DB設計.md)
- [開発ガイドライン（AGENTS.md）](../AGENTS.md)
- [運用設計](../docs/運用設計.md)

## 写真APIのエラーと残る接続

写真APIは共通の `error.code`・`error.message`・`error.details` を返します。1枚20 MiB超は413 `PAYLOAD_TOO_LARGE`、非対応形式は415 `UNSUPPORTED_MEDIA_TYPE`、破損・画像の欠落・入力条件違反は422 `VALIDATION_ERROR` です。画素数超過とGIF・WebP・PNGなどのアニメーションは従来どおり422です。分類取得失敗は503 `SCAN_CATEGORIES_UNAVAILABLE`、AI接続不可は503 `OPENROUTER_UNAVAILABLE`、AIの異常応答は502 `OPENROUTER_ERROR` / `INVALID_AI_RESPONSE` です。検証エラーに画像データや生のモデル応答を含めません。

- ブラウザーからの写真送信は共通の `apiFetch` でFastAPIへ直接行い、Firebase IDトークンを付与します。テストではトークン検証をモックしており、実Firebaseログイン・Auth Emulatorとの結合確認は別途必要です。
- 写真と分類マスターを検証した後、AI呼び出し直前に共通の利用回数サービスで家庭の枠を予約します。AI待機中はDBセッションを保持しません。候補が正常に返る場合だけ1回を確定し、候補なしや処理失敗では予約を解放します。この確定は在庫保存とは別です。
- 上限と処理中の枠不足は429（`PHOTO_LIMIT_EXCEEDED`／`PHOTO_SLOT_BUSY`）、予約期限切れは409（`PHOTO_RESERVATION_EXPIRED`）です。解放できなかった予約は有効期限後に枠の集計から外れます。
- 20 MiBはmultipart解析後のファイル単位の制限です。リクエスト全体や解析前の受信制限は別途扱います。
- 写真候補は入力フォームに反映し、利用者が確認してから共通の在庫POSTで登録します。写真分類マスターの読取は既存の直接SQL処理を使います。
