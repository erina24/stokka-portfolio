// UI-014 情報の出典:画面に出している数字や案内文の「もと」を一覧にする
// 中身は lib/sources.ts にまとめている(資料を見直したら、そちらを直す)

import { REFERENCE_DATE, SOURCE_SECTIONS } from "@/lib/sources";
import styles from "./sources.module.css";

export default function SourcesPage() {
  return (
    <div className={styles.content}>
      <h1 className="rs-h1">情報の出典</h1>
      <p className="rs-lead">画面に出している数字や案内のもとになった資料です。</p>

      {SOURCE_SECTIONS.map((section) => (
        <section key={section.heading} className={styles.section}>
          <h2 className={styles.heading}>{section.heading}</h2>
          <p>{section.usage}</p>
          <ul className={styles.list}>
            {section.sources.map((source) => (
              <li key={source.url}>
                {source.publisher}「
                <a href={source.url} target="_blank" rel="noopener noreferrer">
                  {source.title}
                </a>
                」{section.processed && "を加工して作成"}
              </li>
            ))}
          </ul>
        </section>
      ))}

      <p className="rs-hint">参照日:{REFERENCE_DATE}</p>
      <p className={`rs-hint ${styles.allergy}`}>
        アレルギーには対応していません。苦手なものに登録お願いします。
        <br />※ 商品の中の材料までは確認できません。原材料表示を必ず確かめてください。
      </p>
    </div>
  );
}
