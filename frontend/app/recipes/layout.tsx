import type { Metadata } from "next";

export const metadata: Metadata = { title: "レシピ | STOKKA" };

// 共通の枠(見出し・下のタブ・ログイン確認)は page.tsx で付ける。
// 開いた元(?from=disaster)で下のタブを変えるため(layout では URL の ? 以降を読めない)
export default function RecipesLayout({ children }: { children: React.ReactNode }) {
  return children;
}
