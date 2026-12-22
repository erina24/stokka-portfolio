# Frontend

備蓄品ローリングストックアプリ「STOKKA」のフロントエンド(Next.js)です。

> 画面の見た目は 12/12 の最新モック(`docs/mock`)に合わせています。ログインしたあとの主な画面は、上のヘッダー(STOKKA・設定)と下のタブ(**ストック / 登録 / レシピ / 災害時**)が共通です(`app/ExistingScreenFrame.tsx`)。画面の内容は [画面設計](../docs/画面設計.md) を見てください。
>
> 画面は **お試しデータ(mock)** と **本物の API(api)** を切りかえて動かせます。切りかえ方は下の「お試しデータと本物の API」を見てください。

- アプリ全体の起動手順:[ルート README](../README.md)
- 開発のルール・Docker Compose の詳しい説明:[AGENTS.md](../AGENTS.md)
- ブランチ・PR のルール:[運用設計](../docs/運用設計.md)

## 画面の一覧

| URL                                         | 画面                                         |
| ------------------------------------------- | -------------------------------------------- |
| `/`                                         | TOP(表紙)                                    |
| `/login`・`/signup`・`/reset-password`      | ログイン・新規登録・パスワード再設定         |
| `/home`                                     | ホーム(画面設計 v0.7 で廃止・使わない)       |
| `/family`                                   | 家族設定                                     |
| `/items`                                    | ストック一覧                                 |
| `/items/[id]`                               | ストックの修正・削除(登録画面をそのまま使う) |
| `/items/new`・`/items/new/photo`            | 食品を登録(手入力する・写真で登録)           |
| `/items/templates`                          | 食品から選ぶ                                 |
| `/items/recommended`                        | おすすめの備蓄                               |
| `/shopping-list`                            | お買い物リスト                               |
| `/suggest`                                  | 今日のごはん                                 |
| `/suggest/3days`                            | 災害時のメニュー                             |
| `/recipes/[id]?suggestion_id=…`             | レシピ詳細と「作った」                       |
| `/settings`                                 | 設定                                         |
| `/plans`・`/plans/success`・`/plans/cancel` | プランと利用状況・決済のあと                 |
| `/sources`                                  | 情報の出典(ログインなしで見られる)           |
| `/health`                                   | 開発環境の接続確認                           |
| `/dev/shared-ui`                            | 共通の部品の見本(開発用)                     |

## 技術スタック

| 種別           | 使っているもの                  | バージョン                           |
| -------------- | ------------------------------- | ------------------------------------ |
| 言語           | TypeScript                      | 5.9.2                                |
| フレームワーク | Next.js(App Router)             | 16.4.6                               |
| UI             | React / React DOM               | 19.3.1                               |
| ログイン       | Firebase(Web SDK)               | 12.19.0                              |
| 入力チェック   | Zod                             | 4.6.7                                |
| 書式そろえ     | Prettier                        | 3                                    |
| 実行環境       | Node.js                         | 22(Docker イメージ `node:22-alpine`) |
| パッケージ管理 | npm(`package-lock.json` を使う) |                                      |

- ログイン(Firebase Authentication・メール+パスワード/Google)の設定は [環境変数の設定](../docs/環境変数の設定.md) を見てください。
- PR を出すと **Frontend CI** が `prettier --check .`(書式)と `tsc --noEmit`(型)を確かめます。出す前に下の「主なコマンド」で同じことを確かめられます。

## 起動のしかた

### A. Docker Compose で起動する

初回はルートの `.env.example` を `.env` にコピーしてDB用のパスワードを設定します。詳しくは [環境変数の設定](../docs/環境変数の設定.md) を参照。

起動・止め方・確認画面(<http://localhost:3002/health>)は [ルート README の「開発の始め方」](../README.md#開発の始め方) のとおりです。ここではフロントだけに関係することを書きます。

- フロントは、コンテナの中では 3000 番で動いていて、PC からは **3002 番** で見ます(`compose.yaml` の `3002:3000`)
- フロントからバックエンドへの接続は <http://localhost:3002/api/health> で確かめられます
- `frontend/` のコードを変えたら、フロントだけビルドし直すと反映されます(いまはフォルダをコンテナにつないでいないため、保存しただけでは変わりません)

```sh
docker compose up -d --build frontend
docker compose logs -f frontend   # フロントのログを見る
```

「食品から選ぶ」の食品や、レシピの見本は、DB に入れておく必要があります。はじめに1回、次のコマンドで入れます(何回やっても同じ中身になります)。

```sh
docker compose exec backend python seed.py
```

### B. PC で直接起動する(フロントだけ手元で動かしたいとき)

Node.js 22 が必要です。バックエンドなどは Docker で起動しておきます。

```sh
# いちばん上のフォルダで(バックエンド・PostgreSQL・Redis が起動します)
docker compose up -d backend

# frontend フォルダで
cd frontend
npm ci
```

バックエンドの場所を `BACKEND_URL` で教えてから起動します。

Windows(PowerShell):

```powershell
$env:BACKEND_URL = "http://localhost:8000"
npm run dev
```

Mac / Linux:

```sh
BACKEND_URL=http://localhost:8000 npm run dev
```

ブラウザで <http://localhost:3000> を開きます。

3000 番がほかで使われているときは、`--port` で番号を変えます。このときも `BACKEND_URL` が必要です(ないとバックエンドにつながらず 502 になります)。

Windows(PowerShell。同じウィンドウで上の `$env:BACKEND_URL = ...` をしていれば2行目だけでOK):

```powershell
$env:BACKEND_URL = "http://localhost:8000"
npm run dev -- --port 3003
```

Mac / Linux:

```sh
BACKEND_URL=http://localhost:8000 npm run dev -- --port 3003
```

ブラウザで <http://localhost:3003> を開きます。

#### CORS の設定(PC で直接起動するとき)

`api` モードでは、ブラウザから FastAPI を直接呼びます。バックエンドは `CORS_ALLOW_ORIGINS` に書いた画面の URL からしか呼べず、書かないときは `http://localhost:3002`(Docker の画面)だけです。PC で直接起動して 3000 番・3003 番で開くときは、ルートの `.env` にその URL を足して(カンマ区切りで複数OK)、バックエンドを作り直します。

```sh
# ルートの .env(例: Docker の画面と 3003 番の両方を使うとき)
CORS_ALLOW_ORIGINS=http://localhost:3002,http://localhost:3003
```

```sh
docker compose up -d --force-recreate backend
```

`*` は使えません。くわしくは [環境変数の設定](../docs/環境変数の設定.md) を見てください。

## お試しデータと本物の API

`NEXT_PUBLIC_STOCK_API` で切りかえます。ストック・レシピ詳細・「作った」は同じ切りかえを使います。

| 値                         | 動き                                                                                                                                 |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `mock`(書かないときもこれ) | ブラウザの中(localStorage)だけに保存するお試しデータ。ログインなしで画面を見られます。画面の上に「お試しデータ」と出ます             |
| `api`                      | FastAPI(`NEXT_PUBLIC_API_BASE_URL`)を呼びます。ログインが必要で、していなければ `/login` へ移ります。家族設定がまだなら `/family` へ |

お試しデータでレシピ詳細と「作った」を見るとき(AI の食事提案なしで見られます):

```powershell
cd frontend
$env:NEXT_PUBLIC_STOCK_API = "mock"
npm run dev -- --port 3003
```

先に <http://localhost:3003/items> でストックをいくつか登録してから、<http://localhost:3003/recipes/901?suggestion_id=1> を開きます。

## 環境変数

値はルートの `.env.example` を見本にして、`.env` に書きます。ここには名前と役目だけ書きます(本物の値は Git にのせません)。

| 名前                                   | 使うところ                                                           | Docker Compose のとき                            | PC で直接起動するとき                            |
| -------------------------------------- | -------------------------------------------------------------------- | ------------------------------------------------ | ------------------------------------------------ |
| `BACKEND_URL`                          | `app/api/health/route.ts`(サーバー側からバックエンドを呼ぶ)          | `http://backend:8000`(`compose.yaml` で設定ずみ) | `http://localhost:8000`                          |
| `NEXT_PUBLIC_STOCK_API`                | `lib/stock/api.ts` など(お試しデータか本物の API か)                 | 未設定(= `mock`)                                 | `mock` か `api`                                  |
| `NEXT_PUBLIC_API_BASE_URL`             | `lib/apiClient.ts`(ブラウザから FastAPI を呼ぶ場所)                  | `http://localhost:8000`                          | `http://localhost:8000`                          |
| `CORS_ALLOW_ORIGINS`                   | バックエンド(`backend/core/cors.py`)。FastAPI を呼んでいい画面の URL | `http://localhost:3002`(書かないときもこれ)      | 実際に開く画面の URL を足す(上の「CORS の設定」) |
| `NEXT_PUBLIC_FIREBASE_API_KEY` など3つ | `lib/firebase.ts`(Firebase の Web 設定。`AUTH_DOMAIN`・`PROJECT_ID`) | `.env` の値                                      | `frontend/.env.local`                            |
| `NEXT_PUBLIC_USE_AUTH_EMULATOR`        | `lib/firebase.ts`(`1` でローカルの Auth Emulator を使う)             | `.env` の値(書かないときは `0`)                  | `frontend/.env.local`                            |
| `NEXT_PUBLIC_AUTH_EMULATOR_URL`        | `lib/firebase.ts`(Auth Emulator の場所)                              | `http://127.0.0.1:9099`                          | `frontend/.env.local`                            |

- `NEXT_PUBLIC_*` はブラウザーへ公開されます。Firebase Web設定以外の秘密情報・秘密鍵は入れません。
- ルートの `.env` はCompose用です。Next.jsをPCで直接起動する場合は `frontend/.env.local` かシェルの環境変数を使います。
- 有料プランのテスト決済(Stripe)に使う `STRIPE_SECRET_KEY`・`STRIPE_WEBHOOK_SECRET`・`STRIPE_PRICE_ID_LIGHT`・`STRIPE_PRICE_ID_FAMILY`・`APP_BASE_URL` は **バックエンド側** の設定です。フロントには入れません。くわしくは [バックエンドの README](../backend/README.md) を見てください。
- `.env` で始まるファイルは Docker のイメージに入りません(`.dockerignore`)。

## 主なコマンド

`frontend` フォルダで実行します。

| コマンド                            | すること                                                  |
| ----------------------------------- | --------------------------------------------------------- |
| `npm ci`                            | `package-lock.json` のとおりにインストールする            |
| `npm run dev`                       | 開発サーバーを起動する(保存すると画面に反映)              |
| `npm run build`                     | 本番用にビルドする                                        |
| `npm run start`                     | ビルドしたものを起動する                                  |
| `npx prettier --check .`            | 書式がそろっているか確かめる(CI と同じ)                   |
| `npx prettier --write <ファイル>`   | 書式をそろえる                                            |
| `npx tsc --noEmit`                  | 型のまちがいがないか確かめる(CI と同じ)                   |
| `npm run test:stock-form-payload`   | 登録画面から API に送る中身のテスト                       |
| `npm run test:stock-expiry`         | ストックの期限の並べ方・表示のテスト                      |
| `npm run test:stock-tags`           | 用途タグ(付ける・しぼりこむ)のテスト                      |
| `npm run test:stock-templates`      | 食品から選ぶ(ひな形)のテスト                              |
| `npm run test:stock-edit`           | ストックの修正のテスト                                    |
| `npm run test:cook-preview`         | 「作った」ポップアップの計算のテスト                      |
| `npm run test:recipe-audience`      | レシピ詳細の人数の表示のテスト                            |
| `node --test tests/<名前>.test.cjs` | `.cjs` のテストを1つ動かす(例 `tests/shared-ui.test.cjs`) |

ライブラリを足すときは `npm install <名前>` を使い、`package.json` と `package-lock.json` の両方をコミットします。

## フォルダ構成

```
frontend/
├── app/                        # 画面とAPI(Next.js の App Router)
│   ├── layout.tsx              # 全ページ共通の枠
│   ├── ExistingScreenFrame.tsx # ログイン後の共通の枠(上のヘッダー・下のタブ・ログイン確認)
│   ├── page.tsx                # /:TOP(表紙)
│   ├── login/ signup/ reset-password/ # ログイン・新規登録・パスワード再設定
│   ├── home/                   # /home:ホーム(画面設計 v0.7 で廃止・使わない)
│   ├── family/                 # /family:家族設定
│   ├── items/                  # ストックの画面
│   │   ├── layout.tsx          # 共通の枠をつける(ItemsFrame)
│   │   ├── page.tsx            # /items:ストック一覧
│   │   ├── new/                # /items/new:食品を登録(手入力・写真・用途タグ)
│   │   ├── [id]/page.tsx       # /items/123:ストックの修正・削除(new/page をそのまま使う)
│   │   └── templates/          # /items/templates:食品から選ぶ
│   ├── (recommended-stock)/items/recommended/ # /items/recommended:おすすめの備蓄
│   ├── shopping-list/          # /shopping-list:お買い物リスト
│   ├── suggest/                # /suggest:今日のごはん、/suggest/3days:災害時のメニュー
│   ├── recipes/[id]/           # /recipes/[id]:レシピ詳細と「作った」
│   ├── settings/               # /settings:設定
│   ├── plans/                  # /plans:プランと利用状況・決済のあと
│   ├── sources/                # /sources:情報の出典
│   ├── health/                 # /health:開発環境の接続確認
│   ├── dev/shared-ui/          # /dev/shared-ui:共通の部品の見本
│   └── api/health/route.ts     # /api/health:バックエンドの /health を呼んで結果を返す
├── components/
│   ├── AuthGate.tsx            # ログインが必要な画面を包む
│   ├── shared-ui/              # 共通の部品(ヘッダー・下のタブ・ボタン・確認ダイアログ・分類の絵)
│   └── cook/CookConfirmDialog.tsx # 「作った」の確認ポップアップ
├── hooks/useAuth.ts            # ログインの状態を読む
├── lib/
│   ├── apiClient.ts            # FastAPI を呼ぶ共通の関数(Firebase のトークン・エラーの読み方)
│   ├── firebase.ts             # Firebase の初期化(エミュレーター切りかえ)
│   ├── stock/                  # ストックの型・入力チェック・期限・用途タグ・ひな形・API(mock 切りかえ)
│   ├── stocks/                 # 登録画面から API へ送る形にする(README あり)
│   ├── cook/                   # 「作った」の型・計算・API
│   ├── recipe/                 # レシピ詳細の型・API・人数の表示
│   └── *.ts                    # 家族・お買い物リスト・今日のごはん・災害時のメニュー・プラン・利用回数など
├── public/                     # 画像・フォント(分類の絵は public/shared-ui/categories)
├── tests/                      # テスト(上の「主なコマンド」)
├── Dockerfile                  # Docker で動かす設定(npm ci → npm run dev)
├── tsconfig.json               # `@/` で frontend/ からの場所を書ける
├── package.json
└── package-lock.json
```

## うまく動かないとき

| こまっていること                                          | 見るところ                                                                                                                                                                                  |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 画面で「接続に問題があります」と出る                      | `docker compose ps` でバックエンドが動いているか。`docker compose logs backend`                                                                                                             |
| <http://localhost:3002> が開かない                        | `docker compose ps` で frontend が動いているか。ほかのアプリが 3002 番を使っていないか(調べ方は [AGENTS.md の「ポートの確認」](../AGENTS.md)。Windows は `netstat -ano \| findstr ":3002"`) |
| PC で直接起動したら接続に失敗する                         | `BACKEND_URL` を `http://localhost:8000` にしたか。`docker compose up -d backend` をしたか                                                                                                  |
| PC で直接起動した画面で、API を呼ぶと CORS のエラーになる | `.env` の `CORS_ALLOW_ORIGINS` に開いている画面の URL(例 `http://localhost:3003`)を足して、`docker compose up -d --force-recreate backend`                                                  |
| コードを変えたのに Docker の画面が変わらない              | `docker compose up -d --build frontend` でビルドし直す                                                                                                                                      |
| 「食品から選ぶ」に何も出ない                              | `docker compose exec backend python seed.py` で食品・レシピを入れる                                                                                                                         |
| `npm run dev` のあと `tsconfig.json` などが変わった       | Next.js が自動で書きかえたもので、エラーではありません。コミットせず `git restore frontend/tsconfig.json frontend/next-env.d.ts` で戻します。`git add` は変えたファイルだけにします         |
| PR の Frontend CI が落ちた                                | `npx prettier --check .` と `npx tsc --noEmit` を手元で動かし、出たファイルを直す                                                                                                           |

## 関連ドキュメント

- [要件定義](../docs/要件定義.md)
- [画面設計](../docs/画面設計.md)
- [API 設計](../docs/API設計.md)
- [技術選定](../docs/技術選定.md)
- [テスト設計書](../docs/テスト設計書.md)
- [共通UIの使い方](../docs/共通UIの使い方.md)
- [CI](../docs/CI.md)
- デモ環境構築の内部資料は同梱していません。公開用の起動手順は[ルートREADME](../README.md)を参照してください。
- [バックエンドの README](../backend/README.md)

## 写真から備蓄を登録 (#22 / #30)

APIモードでは「写真で登録」または「写真で入れる」から `/items/new/photo` を開きます。共通の `apiFetch` がFirebase IDトークンを付け、元画像を `FormData` でFastAPIの `/v1/stocks/scan` に直接送信します。候補を確認・修正して保存すると、共通の在庫POSTに `input_method: "photo"` を送ります。読み取れない場合は再試行するか、候補を破棄して手入力に切り替えられます。再読み取りを始めると以前の候補を破棄します。期限なしの一覧対応と、自由分類名なしの「そのほか」（#128）が揃うまでは、該当する写真候補の保存を画面で案内して止めます。

スマートフォンでは写真欄をタップし、端末が表示する写真ライブラリまたはカメラを選びます。JPEG・MPO・HEIC/HEIF・PNG・WebP・GIFの静止画に対応します（1枚20 MiB・6000万画素まで）。動画、アニメーション画像、その他の形式は読み取れません。商品名や期限が写った写真を最大2枚、順不同で選びます。通常はそのまま読み取り、必要なときだけ「写真の向きを調整（任意）」から各写真の回転を選びます。HEIC/HEIFとMPOの主画像のJPEG変換、画像の回転はサーバーで行います。

FastAPIやFirebaseへの接続が失敗した場合、APIの `ApiError` に含まれる利用者向けメッセージを表示します。トークンがない場合も独自に認証を迂回せず、バックエンドが401で拒否します。Firebase Web設定・Auth Emulator設定が不足している環境では、実ログインを伴う写真送信は確認できません。外部写真AIを使う実呼び出しは、APIキーと送信内容を確認してから行います。

写真API呼び出しのテスト（`frontend/` で実行）：

```sh
node --test tests/photo-scan-api.test.cjs
npm run test:stock-form-payload
npx tsc --noEmit
```

テストでは共通API関数・認証トークン取得・Fetch応答を差し替え、直接送信先、FormData、Bearerヘッダー、候補反映、要確認項目、エラー表示を確認します。実際のFirebaseログインや写真AI呼び出しとは別です。

### 今日のごはんの表示確認（開発時）

`npm run dev` で `/suggest` を開くと、Draft #140（`7486ebee8c3ae041c531fe3755ff4508b35077c1`）§7-3・§10を参照した表示例を確認できます。提案の公開APIや実際の家庭データには接続しません。在庫の認証モードは既存画面と共通です。

既定は候補3件です。URLに `?preview=single`、`?preview=empty`、`?preview=network`、`?preview=stale` を付けると、1件、候補なし、通信失敗、以前の結果を残した失敗を確認できます。代表的なAPIエラーには `?preview=UNAUTHORIZED`、`?preview=FAMILY_NOT_CONFIGURED`、`?preview=RECIPE_LIMIT_EXCEEDED`、`?preview=AI_OUTPUT_INVALID` を使います。再読み込みもモック応答だけを使います。
