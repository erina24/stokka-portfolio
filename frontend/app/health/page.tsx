"use client";

import { useCallback, useEffect, useState } from "react";

type Health = {
  status: string;
  postgres?: string;
  redis?: string;
  message?: string;
};

export default function Home() {
  const [health, setHealth] = useState<Health | null>(null);
  const [loading, setLoading] = useState(true);
  const [requestError, setRequestError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    setRequestError(null);
    try {
      const response = await fetch("/api/health", { cache: "no-store" });
      const body = (await response.json()) as Health;
      setHealth(body);
      if (!response.ok && !body.message) {
        setRequestError(`APIがエラーを返しました (HTTP ${response.status})`);
      }
    } catch {
      setHealth(null);
      setRequestError(
        "ヘルスチェックAPIに接続できません。フロントエンドの起動状態を確認してください。",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const overall = loading ? "checking" : health?.status === "ok" ? "ok" : "error";

  return (
    <main className="screen">
      <section className="panel" aria-labelledby="title">
        <header className="header">
          <div className="brand">
            <span className="brand-icon">R</span>
            <span>
              ROLLING STOCK<small>開発環境モニター</small>
            </span>
          </div>
          <span className="local">
            <i />
            LOCAL
          </span>
        </header>

        <div className="intro">
          <p className="kicker">
            SYSTEM CHECK <span>01 / 01</span>
          </p>
          <h1 id="title">サービスの状態</h1>
          <p>フロントエンドからAPIとデータサービスへの接続を確認します。</p>
        </div>

        <div className={`overall ${overall}`} aria-live="polite">
          <span className="overall-icon">{loading ? "…" : overall === "ok" ? "✓" : "!"}</span>
          <span className="overall-text">
            <small>全体ステータス</small>
            <strong>
              {loading ? "確認中" : overall === "ok" ? "すべて正常です" : "接続に問題があります"}
            </strong>
          </span>
          <span className="badge">
            <i />
            {loading ? "CHECKING" : overall === "ok" ? "OPERATIONAL" : "ATTENTION"}
          </span>
        </div>

        <div className="list-heading">
          <h2>接続先</h2>
          <span>3 SERVICES</span>
        </div>
        <div className="services">
          <Service
            name="FastAPI"
            detail="アプリケーション API"
            value={loading ? "checking" : requestError ? "error" : "ok"}
          />
          <Service
            name="PostgreSQL"
            detail="リレーショナルデータベース"
            value={loading ? "checking" : (health?.postgres ?? "error")}
          />
          <Service
            name="Redis"
            detail="インメモリキャッシュ"
            value={loading ? "checking" : (health?.redis ?? "error")}
          />
        </div>

        {(requestError || health?.message) && (
          <p className="error-message" role="alert">
            {health?.message ?? requestError}
          </p>
        )}

        <footer className="footer">
          <span>FASTAPI / HEALTH</span>
          <button onClick={() => void refresh()} disabled={loading}>
            <span className={loading ? "spin" : ""}>↻</span> 再確認
          </button>
        </footer>
      </section>
      <p className="note">
        ROLLING STOCK <b>·</b> DEVELOPMENT ENVIRONMENT
      </p>
    </main>
  );
}

function Service({ name, detail, value }: { name: string; detail: string; value: string }) {
  const state = value === "ok" ? "ok" : value === "checking" ? "checking" : "error";
  return (
    <div className="service">
      <span className="service-icon">
        {name === "FastAPI" ? "⌘" : name === "PostgreSQL" ? "▤" : "◈"}
      </span>
      <span className="service-name">
        <strong>{name}</strong>
        <small>{detail}</small>
      </span>
      <span className={`service-state ${state}`}>
        <i />
        {state === "ok" ? "接続成功" : state === "checking" ? "確認中" : "接続失敗"}
      </span>
    </div>
  );
}
