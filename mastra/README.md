# 食事提案Mastra内部サービス（Issue #20・PR #93）

Node **22.22.0**、`mastra/` に配置し、`npm start` で4111番へHTTP受付を起動します。外部ポート公開は不要です。実装済みなのはFastAPIとの内部通信・2段階Agent・検索Tool・形式／取得IDの検証です。公開API・保存・利用回数・在庫割当・最終的な業務判定は未接続です。

## 起動・依存

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm start
```

`@mastra/core 1.66.0`、`zod 4.4.3`を固定してlockfileを使います。Workflow・Mastra CLI・追加Webフレームワークは導入していません。実験の固定データ・独自材料行形式・TC採点・献立差し替えは本番へ持ち込みません。

| 設定 | 値・役割 |
| --- | --- |
| `LOG_ENV` | `development`は起動DEBUG＋INFO、`production`・未設定・空はINFO。不正値は値を記録せず固定WARNを出しINFOへ戻す。既存WARN／ERRORとSDK抑制は両環境で維持 |
| `PORT` | 既定4111。Compose内部のみ |
| `BACKEND_RECIPE_SEARCH_URL` | `http://backend:8000/internal/v1/recipes/search` |
| `MASTRA_INTERNAL_TOKEN` | Backendと共通のサービス専用Bearer。実値を記録しない |
| `MEAL_AGENT_TIMEOUT_SECONDS` | 既定220秒、2段階全体の上限 |
| `OPENROUTER_API_KEY` | Mastraの実モデル接続用。Frontendへ渡さない |
| `MEAL_AGENT_MODEL` | 既定 `openrouter/google/gemma-4-26b-a4b-it`。Composeでは空欄でも既定値を使います。直接起動で既定値を使う場合は未設定にします |

署名鍵 `MEAL_CONTEXT_SIGNING_KEY` は**Backendだけ**に置きます。Mastraでは読み取りません。Composeでの起動と変数の割当は [環境変数の設定](../docs/環境変数の設定.md#mastraとのローカル連携) を参照してください。

起動時は安全な固定`meal_http_listening`（INFO）を出し、開発時だけ`meal_logging_configured`（DEBUG）も出します。これらはHTTP受付の起動情報であり、AI・DBの疎通成功を意味しません。起動ログの出力失敗でHTTPを停止せず、失敗したログの原文を別経路へ出しません。SDKの`noopLogger`、空本文診断、内部HTTPの固定エラー処理は変更しません。

環境切替は[設定手順](../docs/環境変数の設定.md#log-environment)を参照してください。`NODE_ENV`・`APP_ENV`・モデル・認証・接続先は切り替えません。

## HTTPと認証

| メソッド・パス | 動作 |
| --- | --- |
| `GET /health/live` | HTTP稼働時200 |
| `GET /health/ready` | 必要なキー／内部URL／モデル／設定形式が揃って受付可能なら200、不足・不正なら503 |
| `POST /internal/v1/meal-proposals` | 専用BearerでBackendを認証し、2段階生成。`X-Meal-Context` はこの呼出しの検索専用資格情報として保持 |

ヘルスチェックは外部AI・DB・検索APIを呼びません。ready=200はキーの有効性・外部AIの疎通成功の保証ではありません。不足設定でもliveは稼働し、生成は503で拒否します。

FastAPIからは、`kind`（today／three_days）、`mode`（normal／no_fire／no_cooking_water）、`members`、`stocks`、`cooking_time_minutes` の内部専用JSONを受け取ります。呼び名・家庭／ユーザー識別子・メール・在庫ID／商品名・認証情報は入れません。メンバーの参照はリクエスト内の `m1` 等、Decimal量は文字列、不明量はnullです。未知の項目・モデルやURLの指定を拒否します。詳細な型は `src/contract.mjs`、Backend側の生成は `services/meal_agent_scope.py` が担当します。

Toolは `POST /internal/v1/recipes/search` へ本文 `{}` と署名トークンのBearerだけを送ります。家庭・在庫小分類・モードはBackendが署名・認可・DB参照に基づいて決め、モデルから渡しません。Backendは署名の用途・期限に加え、実行中台帳・現在の家庭との一致を確認します。現在のローカル構成は**Backend 1 worker**が前提です。複数workerは台帳共有が後続対応となり、そのまま増やすと別workerへのコールバックが拒否されます。

検索結果は既存DB検索の `candidate_ids`・`recipes`・`alternative_relations`。材料・タグ・直接代替・note・group_code・NULL・Decimal文字列を維持します。主候補と取得済み代替は区別します。正常な0件と、401／DB障害／timeout等の検索失敗を区別し、エラーを空候補へ補正しません。

モデルに渡す検索結果では、通常食対象者の苦手タグが照合可能な場合、主料理に該当者がいない代替関係を除きます。不要になった代替レコードも除きますが、主候補または別の必要な代替として使うものは残します。自由入力の苦手や通常食対象者がいない場合は未確定の扱いを変えません。内部の取得済みID台帳とBackendの本人限定導出・安全検証は元の検索結果を使います。

## 2段階Agentと内部出力

1. 提案Agent：JSON強制指定なし・Tool選択autoで必ず `searchRecipes` を実行し、取得レシピから選ぶ。
2. 整形Agent：元回答だけを指定schemaへ転記する。Tool・取得レシピ・認証情報は渡さず、欠落・ID・数量を補完／修正しない。
3. コード検証：JSON・schema・取得ID・内容保持・終了理由を別々に確認。Backendでも実検索台帳と突き合わせる。全文コードフェンスだけを両側で同条件（ASCIIの空白・タブ・CR/LF）で解析時に外せますが、原文は変更しません。前後に説明文がある場合の部分抽出や自動補正は行いません。

内部の整形schemaは、`selections[]` の各項目を `recipe_id`・`reason`・`alternatives[]` とし、AIが出力する代替料理の項目は `recipe_id` のみです。代替対象者はBackendのPythonで確定します。空候補は明示的な空配列です。**これは公開APIのJSON、9食の枠、候補順位・上位件数の最終仕様ではありません。** それらと数量・水・苦手の正しさは後段で検証します。設定値のmaxSteps=5・maxOutputTokens=8192は内部の実行上限で、業務合格条件ではありません。

`generateProposal` の応答は、`stage1`（元回答）、`stage2`（整形時の元回答）、`formatted`（JSON）、`search`（実Tool実行・取得ID）、`validation`（形式・保持の個別判定）を分けて返します。元回答を上書きしません。`readyForDomainValidation` は後段へ渡せるという意味だけで、`domainValidation` はpendingのままです。

各呼出しでAgent・Tool・取得ID台帳・HTTP認証クロージャを作り直します。会話履歴・メモリー・保存・トレースを登録せず、本文・ヘッダー・提供側の生例外をログへ出しません。Mastra 1.66.0では `__setLogger(noopLogger)` でAgentの実ロガーを抑制しています。依存更新時には再確認してください。

元回答が文章だけでも整形へ進みますが、コードによる完全な内容保持はunverifiedのためBackendの正常採用にはしません。schema違反、未取得ID、生成途中終了も修正せず別に診断します。

## 期限・中断・内部エラー

- Backend全体240秒、Mastraの両段階全体220秒、検索1回10秒。受信からの単調時計による締切で制限し、ソケットtimeoutだけには依存しません。同期的なJSON解析・検証・応答JSON化の後にも確認し、超過結果を成功として送信しません。Backendの検索子処理は共通締切の残り時間を超えません。
- HTTP切断・期限切れ・プロセス終了でAbortSignalを両Agent・検索へ渡します。中断を無視する生成の完了を待ち続けず、timeoutは504。
- 接続・検索・AI障害は安全な固定コードで502。認証不正401、入力不正422、本文サイズ超過413。これらは**内部用**で、公開APIのエラー契約ではありません。
- 本文1MiB、検索／Backend受信応答8MiBの上限。検索の自動再試行・リダイレクト・環境プロキシは使いません。提供側で既に処理された要求の取消・課金取消は保証しません。
- BackendはキャンセルでHTTPを閉じ台帳を解放します。DBは共通締切とキャンセル状態をSQL前後で確認し、検出後の後続SQLを止めます。各SQL制限は残り時間と10秒の短い方です。実行中SQL・接続確立・ネットワーク待ちの即時強制停止は保証せず、ドライバーが戻るまでスレッドが残り得ますが、後続SQL・結果採用・保存は行いません。

## テスト

```sh
npm test
npm run check
```

Node標準テスト、実Mastra Agent／Tool、モックモデル・ループバックHTTPを使います。実SDKのOpenRouterモデルルーターもfetchをモックし、APIキーが認証ヘッダーだけに入り、モデル本文へ混入しないことを確認します。実APIキー不要です。HTTP受付・live／ready・Bearer・秘密情報の非混入・0件／障害・不正本文・サイズ・タイムアウト・切断を確認します。

2026-12-01の修正前はNode 44件・Backend 505件が成功していましたが、コードフェンスと期限超過の問題を検出できていませんでした。回帰テストを先に追加して失敗を確認し、コードフェンス・同期処理後の単調時計判定・DB後続SQL停止を修正しています。後者は専用PostgreSQL 17・マイグレーション0010とモックモデルの実HTTP結合を含み、2家庭の並列生成でも取得IDが混在しないことを確認しました。Firebase検証はモックです。`npm start`からlive／readyの200、Node構文・Ruff・差分チェックも成功しています。

3件修正直後の結果はNode 22.22.0で**46件成功**、専用PostgreSQLとモックモデルを含むBackend全体は**520件成功**（いずれも失敗0・スキップ0）です。新規Backendビルド・pip check・Ruff・構文・差分も確認しました。旧 `test:transport` の3ケースもホストNode 24で補助回帰確認済みで、正式なNode 22.22.0全体テストとは区別します。

最新main `ec2c2ba`（在庫タグDB・0011）取り込み後の最終結果は、**Backend 534件・Node 22.22.0で46件成功、失敗0・スキップ0**です。在庫タグの非干渉・モデル入力への非混入も確認しました。

`tests/internal-http-peer.mjs` は**テスト専用**のHTTP起動入口で、モデル提供部分だけを合成応答に置き換えます。専用DBのBackendテストと組み合わせると、通常のmain.appを18590番で起動し、Python→本番Node HTTP入口→実Agent Tool→Backend内部検索→実PostgreSQL→JSON整形を確認できます。隔離ネットワークで `BACKEND_RECIPE_SEARCH_URL` をそのテスト入口へ向け、Backendテストに `TEST_MASTRA_URL` と破棄可能な `TEST_DATABASE_URL` を指定します。**本番の起動は必ずnpm startで、テストpeerは使いません。**

既存の `npm run test:transport -- <Backendテストイメージ>` は、元の汎用同期通信クライアントと検索スタブの回帰確認用として残しています。これは本番認証／実DBのテストとは別です。

未確認：実Gemma／OpenRouter、実Firebase、GitHub Actions上のCI実行、正式シードでの品質、画面。公開API・数量／水量・在庫割当・保存・利用回数・9食の業務採点も今回の対象外です。#86・#90・#95・#101はmain反映済み、#99家族APIは未マージとして扱います。

Backend側HTTP依存は検証版へ固定しました。結合時はBackendイメージの再ビルドも必要です。1 worker・両方向のURL・秘密情報の割当・確認順は[Backend README](../backend/README.md)を参照してください。
