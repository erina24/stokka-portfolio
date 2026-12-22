# STOKKA 共通UIの使い方

共通部品と開発用確認ページを実装済みです。既存のストック・登録・レシピ・災害時・設定などへの組み込みは、各画面の担当者が行います。

## 確認ページ

`frontend` で `npm ci` の後、`npm run dev -- --port 36741` を実行し、[共通UIの確認](http://localhost:36741/dev/shared-ui) を開きます。使用中なら別の空きポートを指定してください。通常、無効、入力エラー、長い日本語、写真読み取り中、生成中を試せます。下タブと設定は確認ページ内で選択状態を切り替えます。すべて表示用のサンプルです。環境変数、認証、バックエンドは不要です。

開発用インジケーターが下タブに重なる場合は、Chromeに表示された Next.js の「N」から **Preferences → Hide** を選べます。掲載画像はこの設定で撮影しました。

[320px](shared-ui-checks/README.md) · [390px](shared-ui-checks/README.md) · [1280px](shared-ui-checks/README.md) · [確認ポップアップ](shared-ui-checks/README.md) · [読み取り中](shared-ui-checks/README.md) · [大分類一覧](shared-ui-checks/README.md)

## 各画面で使うファイル

| ファイル                                                                      | 使い方                                                                                                                                                                                                                                                                                        |
| ----------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [shared-ui.module.css](../frontend/components/shared-ui/shared-ui.module.css) | 一部分から使う場合は、その親に `className={ui.scope}` を付けます。色・文字・余白などは `--stokka-*` を画面のCSS Modulesから参照できます。                                                                                                                                                     |
| [primitives.tsx](../frontend/components/shared-ui/primitives.tsx)             | `Button` は主ボタンが既定で、`variant="secondary"` で副ボタンになります。フォーム送信は `type="submit"` を指定します。 `IconButton` には操作名を `label` で指定します。 `TextField` には `label` と必要に応じて `description`・`error` を渡します。 `Card` は見出しや本文を子要素に取ります。 |
| [primitives.tsx](../frontend/components/shared-ui/primitives.tsx)             | `LoadingStatus` は待機時から配置し、処理が始まったときに `message` を渡します。案内文は動きを減らす設定でも表示され、回転は最大約5秒です。                                                                                                                                                    |
| [ConfirmDialog.tsx](../frontend/components/shared-ui/ConfirmDialog.tsx)       | `title`・`description`・`triggerLabel`・`confirmLabel`・`onConfirm` を指定します。フォームを内包するため、呼び出し元の `form` の外に置きます。キャンセルと Escape で閉じ、確定した場合だけ `onConfirm` が呼ばれます。                                                                         |
| [navigation.tsx](../frontend/components/shared-ui/navigation.tsx)             | ページ全体を切り替えるときは、担当のレイアウトで `AppFrame` に `AppHeader`・`BottomNav` を渡します。 `AppFrame` が `main` と独立したスクロール領域を持つため、既存の `main` や固定ナビは担当画面の切り替え時に外します。                                                                      |
| [categories.ts](../frontend/components/shared-ui/categories.ts)               | `CategoryIllustration category={item.major_category}` に大分類コードを渡します。ラベルを隣に出す場合は既定の空の代替テキストを使えます。単独で意味を伝える場合は `alt` に分類名を渡します。未知のコードや空値には `other` の絵が出ます。                                                      |

一部の部品を先に使う場合は、既存画面のCSSを残し、対象部分の親にだけ `ui.scope` を付けます。画面固有の配置や余白は各担当のCSS Modulesに置きます。 `AppFrame` を使う場合、同じ配置に `ui.scope` を重ねる必要はありません。画面担当はフォーム状態、バリデーション、送信とエラー処理、認証ガードを既存実装に沿って扱います。

## 実装時に照合する遷移

`BottomNav` に `current` と `destinations` を画面側から渡します。行き先が確定・利用可能になったタブだけにURLを設定できます。レシピ詳細をどのタブに含めるかは、遷移元がわかる画面側で決めます。

| 表示     | 現行の経路                                                                                    |
| -------- | --------------------------------------------------------------------------------------------- |
| ストック | `/items`                                                                                      |
| 登録     | 写真は `/items/new/photo`、手入力は `/items/new`。既存の写真読み取りはAPIモードで利用します。 |
| レシピ   | 現行の提案は `/suggest`、詳細は `/recipes/[id]`。新しいタブの入口はチームで確定します。       |
| 災害時   | 現行3日分は `/suggest/3days`。新仕様の入口はチームで確定します。                              |
| ヘッダー | 現行では `/items`(ストック一覧)と `/settings` が利用できます。ログアウト操作は既存の設定画面にあります。    |

初回の進捗保存、7日分生成、APIの追加は今回の組み込み範囲外です。

## フォントとイラスト

最新版モックに含まれる Zen Maru Gothic の400・700を [フォント配信フォルダ](../frontend/public/shared-ui/fonts) に配置しました。[SIL Open Font License 1.1](../frontend/public/shared-ui/fonts/OFL.txt) を同梱しています。共通UIの2ウェイトはアプリと同じ配信元から取得します。既存のルートCSSにある Google Fonts のスタイルシート読み込みは現行画面の設定です。Chromeでその通信を遮断し、確認ページの見出し・入力ラベル・分類名が同梱フォントで描画されることを確認しました。

[大分類SVG](../frontend/public/shared-ui/categories) はモックの11点です。対応は `categoryLabels` を参照してください。冷蔵品 (`chilled`) はモック表示用の分類です。登録・編集フォームで使える選択肢は従来どおりAPIの定義に従います。
