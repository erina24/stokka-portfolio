# STOKKA（ストッカ）

**備える、つかう、買い足す。**

備蓄食品の登録・期限管理から、家族の条件に合う食事提案、買い物リストまでをつなぐWebアプリです。日常の食事で備蓄を使い、買い足す「ローリングストック」を続けやすくすることを目指して制作しました。

4人で開発したスクールのチーム制作物を、公開の了承を得てポートフォリオ用に整理したコピーです。個人で全機能を制作したものではありません。元リポジトリのGit履歴・内部議事録・実環境の設定・DBデータは含めていません。Webアプリのデプロイはしていません。

## 主な機能

- 食品の手入力・ひな形・おすすめからの登録、ストック一覧と期限管理
- 商品写真からAIが入力候補を作成し、利用者が確認・修正して保存
- 家族の年齢区分・苦手な食材・調理条件に合わせた「今日のごはん」
- 災害時の3日分（9食）の献立、火や調理水を使わない条件での提案
- 「作った」によるストック減算と二重減算の防止
- 買い物リスト、用途タグ、初回利用の4ステップ
- Firebase Authenticationによる認証、Stripeテストモードでのプラン変更・解約

## 私の担当範囲

- 画面モック・共通UIと、初回4ステップの導線・未保存入力の保持
- おすすめの備蓄、今日のごはん、災害時メニュー、買い物リストなどの画面
- **写真AI読み取り機能の実装**：OpenRouter経由でGemma 4を呼び出すAPI、読み取り結果の検証・「要確認」の判定、登録フォームへの反映、実商品写真による検証。
- Docker Composeによる開発環境、環境変数・CI・セキュリティ関連の文書整備
- 実画面・APIの結合確認と、担当機能のレビュー・不具合修正

他のメンバーは、チーム全体の進行・認証・決済、食事提案AI・API、DB・ストック管理・レシピ詳細などを担当しました。共通箇所は相談・レビューを通して開発しました。

## 技術構成

| 分野 | 使用技術 |
| --- | --- |
| フロントエンド | Next.js / React / TypeScript |
| バックエンド | FastAPI / Python / SQLAlchemy / Alembic |
| データベース・キャッシュ | PostgreSQL / Redis |
| AI | Mastra / OpenRouter経由のGemma 4 |
| 認証・決済 | Firebase Authentication / Stripe（テストモード） |
| 開発環境・テスト | Docker Compose / GitHub Actions / unittest / Node.jsのテスト |

```mermaid
flowchart LR
  browser[ブラウザ・Next.js] -->|API・IDトークン| api[FastAPI]
  browser -->|ログイン| auth[Firebase Authentication]
  api --> db[(PostgreSQL)]
  api --> cache[(Redis)]
  api -->|写真読み取り| ai[OpenRouter / Gemma 4]
  api -->|献立生成| agent[Mastra]
  agent -->|レシピ検索| api
  agent -->|候補選択・整形| ai
  api -->|決済セッション・契約確認| stripe[Stripe]
  browser -->|決済・解約画面へ| stripe
  stripe -->|Webhook通知| api
```

AIは入力候補や登録済みレシピの選択を担当します。レシピID・家庭のアクセス権・人数・材料量・水量・ストックの減算はプログラム側で検証・計算します。

## ローカル起動

Docker DesktopとDocker Composeが必要です。既存のチーム環境とは別のプロジェクト名を使います。3002・8000番が使用中の場合は、既存プロセスを停止せず別ポートを設定してください。

```sh
cp .env.example .env
# .env の POSTGRES_PASSWORD を自分のローカル開発用の値に設定
# 新規環境だけで実行する。既存DBの設定を書き換えない。
docker compose -p stokka-portfolio up -d --build
docker compose -p stokka-portfolio exec backend alembic upgrade head
docker compose -p stokka-portfolio exec backend python seed.py
```

画面は http://localhost:3002 、接続確認は http://localhost:3002/health です。

基本起動だけでは、実AI・認証・決済の全機能は使えません。モックと実APIの切替、Auth Emulator、APIキー・内部通信用設定は[環境変数の設定](docs/環境変数の設定.md)を参照してください。実AIの呼び出しには外部サービスの料金が発生する場合があります。Stripeはテストモードで使用します。

```sh
# .envでEmulatorの接続設定をそろえた場合
docker compose -p stokka-portfolio --profile auth-emulator up -d --build
# .envでMEAL_AGENT_ENABLED=1とAI・内部通信の設定をそろえた場合
docker compose -p stokka-portfolio --profile auth-emulator --profile meal-agent up -d --build
# この公開用コピーの環境だけを停止（ボリュームを保持）
docker compose -p stokka-portfolio stop
```

秘密鍵・APIキー・実際の利用者データは同梱していません。`.env`や秘密鍵はGitへ追加しないでください。

## 設計・検証資料

- [要件定義](docs/要件定義.md)・[画面設計](docs/画面設計.md)
- [API設計](docs/API設計.md)・[DB設計](docs/DB設計.md)
- [セキュリティ設計](docs/セキュリティ設計.md)・[ログ設計](docs/ログ設計.md)
- [テスト設計書](docs/テスト設計書.md)・[CI手順](docs/CI.md)
- [Frontend](frontend/README.md)・[Backend](backend/README.md)・[Mastra](mastra/README.md)

設計書や各READMEには開発時点の記録も含まれます。過去のテスト結果は公開用コピーを再検証した結果とは区別してください。GitHub Actionsは元の設定を保持していますが、個人リポジトリ上では未実行です。

## 既知の制約

- 写真の読み取りは誤る場合があります。期限の種類などを判別できない項目は空欄・要確認となり、利用者の確認が必要です。
- 期限の種類が未設定、またはお米の推奨される食べきり目安を含むストックでは、食事提案が502になる場合があります。
- 苦手食材の自由入力は保存できますが、提案時の照合には未対応の条件があります。
- アレルギー対応、安全性の保証、本番運用・性能保証を目的としたアプリではありません。
- 公開Webサービスとしてのデプロイは未実施です。

## 制作物・素材の扱い

チームメンバーの貢献と、依存ライブラリ・素材の権利を尊重しています。コードを公開する了承と、第三者による再利用を許諾するライセンスは別のため、独断でMIT等のライセンスは追加していません。

フォントのライセンスは[同梱のOFL](frontend/public/shared-ui/fonts/OFL.txt)を参照してください。表紙や家族などのイラストは公開者本人が制作し、公開可能であることを確認済みです。第三者のロゴ・フォント等には、それぞれの権利・利用条件が適用されます。
