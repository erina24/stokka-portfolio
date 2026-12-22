// TOP 画面(表紙)。えなさんの D案モックの「表紙」にそろえている。
// - 「はじめる」は在庫の画面へ。ログインずみなら一覧、まだならログインの画面へ(在庫の画面の StockAuth が案内する)
// - 前のヘルスチェックの画面は /health に移した
import Image from "next/image";
import Link from "next/link";
import "./items/stock.css";
import "./auth.css";

export default function TopPage() {
  return (
    <div className="rs-app auth">
      <main className="rs-main top">
        <h1 className="top-title">STOKKA</h1>
        <p className="top-sub">ローリングストックのある暮らし</p>
        <Image
          src="/stokka-top.png"
          alt="家族で備蓄品を箱から出して、棚にしまっているイラスト"
          width={840}
          height={469}
          priority
          className="top-image"
        />
        <p className="top-copy">備えて、食べて、買い足す。</p>
        <Link href="/items" className="rs-btn">
          はじめる
        </Link>
        <p className="top-login">
          初めての方は <Link href="/signup">新規登録</Link>
        </p>
      </main>
    </div>
  );
}
