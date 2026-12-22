"use client";

import { useEffect, useState } from "react";
import { Icon } from "@/app/items/Icon";
import { categoryLabels } from "@/components/shared-ui/categories";
import { ConfirmDialog } from "@/components/shared-ui/ConfirmDialog";
import {
  Button,
  Card,
  CategoryIllustration,
  IconButton,
  LoadingStatus,
  TextField,
} from "@/components/shared-ui/primitives";
import styles from "./preview.module.css";

export function SharedUiPreview() {
  const [result, setResult] = useState("");
  const [loading, setLoading] = useState("");
  const [showLongDialog, setShowLongDialog] = useState(false);

  useEffect(() => {
    if (!loading) return;
    const timeout = window.setTimeout(() => setLoading(""), 4500);
    return () => window.clearTimeout(timeout);
  }, [loading]);

  return (
    <div className={styles.stack}>
      <h1>共通UIの確認</h1>
      <Card className={styles.stack}>
        <h2>ボタンと確認</h2>
        <div className={styles.actions}>
          <Button onClick={() => setResult("主ボタンを押しました。")}>登録する</Button>
          <Button variant="secondary" onClick={() => setResult("副ボタンを押しました。")}>
            入力に戻る
          </Button>
          <IconButton
            label="項目を追加する（表示例）"
            onClick={() => setResult("アイコンボタンを押しました。")}
          >
            <Icon name="plus" />
          </IconButton>
          <Button disabled>登録できません</Button>
        </div>
        <label>
          <input
            type="checkbox"
            checked={showLongDialog}
            onChange={(event) => setShowLongDialog(event.target.checked)}
          />{" "}
          長い確認文を表示する
        </label>
        <div>
          <ConfirmDialog
            title="登録内容を確認しますか？"
            description="入力した商品名と賞味期限を確認してください。"
            triggerLabel="確認を開く"
            confirmLabel="確認しました"
            onConfirm={() => setResult("確認しました。")}
          >
            {showLongDialog && (
              <div className={styles.stack}>
                {Array.from({ length: 12 }, (_, index) => (
                  <p key={index}>
                    {index + 1}
                    件目の例です。保管場所と食べきる目安を家族で確認し、期限を過ぎる前に使い切れる量を登録しましょう。
                  </p>
                ))}
              </div>
            )}
          </ConfirmDialog>
        </div>
        <div role="status">{result}</div>
      </Card>

      <Card className={styles.stack}>
        <h2>入力欄</h2>
        <TextField
          label="商品名"
          description="パッケージに書かれた名前を入力してください。"
          placeholder="例：さばの水煮"
        />
        <TextField
          label="賞味期限"
          defaultValue="2026-02-31"
          error="実在する日付を入力してください。"
        />
        <TextField label="保管場所" defaultValue="キッチンの棚" disabled />
        <Button variant="secondary" onClick={() => setResult("長いボタンを押しました。")}>
          賞味期限が近いストックから、家族みんなで食べられるレシピを探す
        </Button>
      </Card>

      <Card className={styles.stack}>
        <h2>処理中の案内</h2>
        <div className={styles.actions}>
          <Button
            variant="secondary"
            onClick={() =>
              setLoading("保存する候補を確認するため、写真から商品名と期限を読み取っています。")
            }
          >
            読み取りの例
          </Button>
          <Button
            variant="secondary"
            onClick={() => setLoading("家族の条件とストックをもとにメニュー候補を生成しています。")}
          >
            生成の例
          </Button>
        </div>
        <LoadingStatus message={loading} />
      </Card>

      <Card className={styles.stack}>
        <h2>大分類のイラスト</h2>
        <ul className={styles.categories}>
          {Object.entries(categoryLabels).map(([code, label]) => (
            <li key={code}>
              <CategoryIllustration category={code} />
              {label}
            </li>
          ))}
          <li>
            <CategoryIllustration category="unknown" />
            未定義の分類
          </li>
        </ul>
      </Card>
    </div>
  );
}
