import { NextResponse } from "next/server";

export const dynamic = "force-dynamic";

export async function GET() {
  const backendUrl = process.env.BACKEND_URL ?? "http://backend:8000";

  try {
    const response = await fetch(`${backendUrl}/health`, {
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    const body: unknown = await response.json();
    return NextResponse.json(body, { status: response.status });
  } catch {
    return NextResponse.json(
      {
        status: "error",
        postgres: "unknown",
        redis: "unknown",
        message: "FastAPIに接続できません。バックエンドの起動状態を確認してください。",
      },
      { status: 502 },
    );
  }
}
