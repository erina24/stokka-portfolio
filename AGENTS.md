# AGENTS.md — 開発ガイドライン

## 作業前と実装ルール

- 作業前にルート `README.md`、`docs/要件定義.md`、変更に関係する設計書、対象アプリのREADME・設定・テストを確認する。
- 技術選定や機能が未決定の場合は確定事項として扱わない。仮設定・動作確認用のバージョンは、確定版と明確に区別する。
- APIキー、パスワード、Firebase秘密鍵、個人情報などの実値をGit、ログ、チャットに載せない。これらをAIへの入力に含めない。`.env` や秘密鍵をコミットしない。
- 家庭ごとのデータへのアクセス権は必ずバックエンドで確認する。フロントエンドの制御だけに依存しない。
- 写真の読み取り結果は入力候補として扱い、保存前に利用者が確認・修正できるようにする。
- AIが返したレシピIDは登録済みレシピと照合し、在庫と水の合計はコードで計算・確認する。AIの出力値をそのまま信頼しない。
- 作ったら必ず動かして確かめる。機能追加・不具合修正では、期待する正常動作や不具合の再現を確認するテストを先に書き、未実装・修正前に失敗することを確認してから実装する。テストのためだけに無関係なツールを追加せず、チームで採用した仕組みを使う。
- 実装後は変更に関係するテストを実行する。画面は実際の操作、Docker・起動設定はビルドと起動・接続確認も行う。文書だけの修正はリンク・記述の整合など、変更に合う方法で確認する。
- PRには、実行した検証と結果、モックで確認した範囲、未確認の部分を分けて書く。起動手順や設定を変えた場合は、関連するREADMEも更新する。
- 他のメンバーの担当ファイルを編集する前にDiscordで相談し、担当者の✅を得る。
- `docker system prune` と `npm audit fix --force` は影響が大きいため、通常の作業では実行しない。

## Docker Compose 開発環境

リポジトリルートの `compose.yaml` では、通常の4サービスを起動する。Firebase Authentication EmulatorとMastraは、それぞれ `auth-emulator` と `meal-agent` profileで追加起動する。

| サービス | 役割 | ローカル接続 |
| --- | --- | --- |
| `frontend` | Next.jsの確認画面・Webフロントエンド | `http://localhost:3002`（コンテナ3000番） |
| `backend` | FastAPI API。`/health` でPostgreSQLとRedisの接続を検査 | `http://localhost:8000` |
| `postgres` | PostgreSQLデータベース。named volumeにデータを保持 | Compose内のみ、5432番 |
| `redis` | Redisキャッシュ | Compose内のみ、6379番 |
| `auth-emulator`（任意profile） | Firebase Authentication Emulator | `127.0.0.1:9099`（認証API）・`127.0.0.1:4000`（管理画面） |
| `mastra`（任意profile） | 食事提案の内部HTTPサービス | Compose内のみ、4111番 |

Compose内の接続先にはサービス名（`backend`、`postgres`、`redis`）を使う。PostgreSQLとRedisはホストへポート公開しない。

### 起動・確認・停止

初回はルートの `.env.example` を `.env` にコピーし、`POSTGRES_PASSWORD` を入力する。既存DBは作成時のパスワードを使い、DBボリュームを消さない。設定の詳細は `docs/環境変数の設定.md` を参照。

ルートディレクトリで実行する。

```sh
docker compose up -d --build
docker compose ps
curl http://localhost:8000/health
curl http://localhost:3002/api/health

# ローカル認証を試す場合だけ、Auth Emulator profile付きで起動
docker compose --profile auth-emulator up -d --build
```

ブラウザで状態を確認するURLは <http://localhost:3002/health>。画面と `/api/health` でFastAPI・PostgreSQL・Redisの状態を確認できる。正常時のAPI結果は `{"status":"ok","postgres":"ok","redis":"ok"}`。

```sh
docker compose logs -f frontend backend
docker compose stop       # コンテナを停止し、保持する
docker compose down       # コンテナとネットワークを削除。DBボリュームは保持
```

`docker compose down -v` はDBデータも削除するため、明示的に必要な場合以外は使わない。

### ポートの確認

現在のポート割り当てはフロント3002、バックエンド8000。3000番と3001番が別プロセスで使われていたため、検証環境ではそれらを停止せずフロントに3002番を割り当てた。ポート競合を調べるには、起動前に次を実行する。

```sh
lsof -nP -iTCP:3000 -sTCP:LISTEN
lsof -nP -iTCP:3001 -sTCP:LISTEN
lsof -nP -iTCP:3002 -sTCP:LISTEN
lsof -nP -iTCP:8000 -sTCP:LISTEN
```

使用中のプロセスを勝手に停止しない。Composeのホスト側ポートを変更した場合は、この文書・README・接続URLを合わせて更新する。

Windows PowerShellでは、ポートの使用状況と接続を次のように確認する。

```powershell
netstat -ano | findstr ":3000"
netstat -ano | findstr ":3001"
netstat -ano | findstr ":3002"
netstat -ano | findstr ":8000"
curl.exe http://localhost:8000/health
curl.exe http://localhost:3002/api/health
```

## 技術とバージョン

- チームの技術選定案（この作業の前提）：フロントエンド Next.js、バックエンド FastAPI、データベース PostgreSQL、キャッシュ Redis。
- `docs/技術選定.md` の採用技術欄には確定バージョンや選定理由がまだ記載されていない。以下のバージョンは実装・Composeで使って動作確認した仮設定であり、チームの確定バージョンではない。
  - フロントエンド: Node.js `22-alpine`、Next.js `16.4.6`、React / React DOM `19.3.1`。npmで管理し、ロックファイルを使う。
  - バックエンド: Python `3.12-slim`。pipで `backend/requirements.txt` から依存関係をインストールする。
  - データベース: PostgreSQL `17`。
  - キャッシュ: Redis `8.2`。
- Firebase Authenticationのローカル開発用Emulatorは `auth-emulator` profileで起動できる。本番では使わず、`FIREBASE_AUTH_EMULATOR_HOST` を空にし、画面の `NEXT_PUBLIC_USE_AUTH_EMULATOR` を `0` にする。
- Mastraは任意の `meal-agent` profileに定義している。通常起動には含まれず、起動・接続の前提は [環境変数の設定](docs/環境変数の設定.md#mastraとのローカル連携) を参照。

### 依存関係の管理

- フロントエンド (`frontend/`): `npm ci` で `package-lock.json` に沿ってインストールする。依存関係を変更したらnpm経由でlockfileも更新する。Dockerfileも `npm ci` を使う。
- バックエンド: Python環境で `pip install -r backend/requirements.txt` を使う。依存関係の追加・更新時は `backend/requirements.txt` を更新し、Composeイメージを再ビルドする。
- バックエンドのDockerは `backend/` 全体を `/app` にコピーし、importは `/app` を基準にする（例: `from schemas.stock import ...`）。`core/`・`models/`・Alembicなども、リポジトリへ追加されれば同じ配置になる。`.dockerignore` で環境変数の実値・秘密鍵・キャッシュ等を除外する。
- Dockerの通常起動は `runtime` ステージ、APIテストは `test` ステージを使う。テスト専用の依存関係は `backend/requirements-test.txt` に分ける。テストツール・依存バージョンの正式採用が未決定の場合、現在の検証用構成を確定事項として扱わない。

## ブランチ・PR・レビュー

詳細は `docs/運用設計.md` に従う。要点：

- 最新の `main` から目的別ブランチを作る。命名は機能 `feature/内容`、不具合 `fix/内容`、文書 `docs/内容`、環境整備 `chore/内容`。
- `main` へ直接pushしない。`--force` を使わない。
- PRには変更内容、確認内容、関連Issue、レビューで見てほしい点を書く。レビューはDiscordで依頼する。レビュー依頼後に追加pushが必要な場合は、先にDiscordで連絡する。
- 作成者以外がレビューする。Approve後は最新変更がレビュー済みか確認してからマージする。軽微な文書・誤字修正の例外など、詳細は運用設計を参照する。
