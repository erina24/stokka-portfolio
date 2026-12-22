# CIによる自動チェック

バックエンドとフロントエンドのチェックは、mainへのPRを作成・更新したときと、mainへpushされたときに実行します。

## バックエンド

- Python 3.12を使用
- Ruffで基本的なコードのミスを確認
- unittestでテストを実行
- PostgreSQL 17のテスト専用DBでDBテストも実行
- Redis 8.2のテスト専用DBでレシピ検索キャッシュの結合テストも実行
- カバレッジを計測し、未確認の行・条件分岐を表示

既存の開発DBや本物のAPIキーは使いません。
カバレッジの最低合格率は、まだ設定していません。

設定ファイル: `.github/workflows/backend-ci.yml`

## フロントエンド

- Node.js 22を使用
- npm ciで必要なパッケージを導入
- Prettierで書式を確認
- TypeScriptで型を確認

自動整形は行わず、問題があればチェックを失敗させます。
画面操作のテストやデプロイは、この設定には含みません。

設定ファイル: `.github/workflows/frontend-ci.yml`

## Mastra

[Mastra CI](../.github/workflows/mastra-ci.yml)は、`mastra/`・Compose・環境変数の見本・Mastra CIの関連ファイルに変更があるmain向けPRとmainへのpushで、[再利用ワークフロー](../.github/workflows/mastra-checks.yml)を呼び出します。Backend CIとFrontend CIは独立しています。

- Composeの通常起動・profile・ポート非公開・変数の受け渡しは、ダミー値で検証します。ローカルでもリポジトリのルートで `python3 .github/scripts/check-mastra-compose.py` を実行できます。
- Node.js `22.22.0` と `mastra/package-lock.json` を使い、`npm ci --ignore-scripts --no-audit --no-fund`、`npm run check`、`npm test`、Dockerイメージのビルドを実行します。#93の `check` はJavaScriptの構文検査です。テストは実キーを渡さず、合成モデル応答とローカルHTTPスタブを使います。

GitHub Actions上での実行は未確認です。Dockerの起動、内部認証、双方向の疎通は、[環境変数の設定](./環境変数の設定.md#mastraとのローカル連携)に記載した手順と内部HTTPの結合テストで確認できます。

## 結果の見方

PRのChecks、またはリポジトリのActionsタブから確認します。
失敗した場合は、そのチェックのログを開いて原因を確認します。

カバレッジのレポートが生成された場合は、実行結果のArtifactsから
backend-coverageをダウンロードできます。保存期間は7日です。
HTMLレポートは、展開したフォルダ内のindex.htmlをブラウザで開きます。

チェックの成功は、アプリ全体の動作保証や自動マージを意味しません。
