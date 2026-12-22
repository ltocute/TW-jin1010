import { createHmac, timingSafeEqual } from "node:crypto";
import { revalidatePath } from "next/cache";
import { NextResponse } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const DEFAULT_REVALIDATE_PATHS = ["/", "/feed.xml", "/llms-full.txt"] as const;

const ALLOWED_STATIC_PATHS = new Set<string>([
  "/",
  "/calendar",
  "/feed.xml",
  "/llms-full.txt",
  "/sitemap.xml",
]);

const ALLOWED_DYNAMIC_PREFIXES = ["/news/", "/reports/", "/stock/"] as const;

/**
 * 常數時間密鑰比對（以 HMAC-SHA256 固定長度雜湊後再做 timingSafeEqual，避免長度洩漏與時序攻擊）
 */
function verifySecretConstantTime(provided: string, expected: string): boolean {
  if (!provided || !expected) return false;
  const key = "tw-jin10-revalidate-hmac";
  const digestA = createHmac("sha256", key).update(provided, "utf8").digest();
  const digestB = createHmac("sha256", key).update(expected, "utf8").digest();
  return timingSafeEqual(digestA, digestB);
}

function isAllowedPath(path: string): boolean {
  if (!path || typeof path !== "string") return false;
  const trimmed = path.trim();
  if (!trimmed.startsWith("/") || trimmed.includes("..") || trimmed.length > 160) {
    return false;
  }
  if (ALLOWED_STATIC_PATHS.has(trimmed)) return true;
  return ALLOWED_DYNAMIC_PREFIXES.some(
    (prefix) => trimmed.startsWith(prefix) && trimmed.length > prefix.length
  );
}

function extractProvidedSecret(request: Request): string {
  const headerToken = request.headers.get("x-revalidate-secret")?.trim();
  if (headerToken) return headerToken;
  const auth = request.headers.get("authorization")?.trim() ?? "";
  if (auth.toLowerCase().startsWith("bearer ")) {
    return auth.slice(7).trim();
  }
  return "";
}

/**
 * On-Demand ISR 快取刷新端點（取代傳統 sleep(3) 雙 GET 暖機）
 * 僅限攜帶 REVALIDATE_SECRET 的後端爬蟲／Cloudflare Worker 呼叫
 */
export async function POST(request: Request) {
  const startMs = Date.now();
  const expectedSecret = process.env.REVALIDATE_SECRET?.trim() ?? "";

  if (!expectedSecret || expectedSecret.length < 16) {
    return NextResponse.json(
      { ok: false, error: "Revalidate secret is not configured" },
      { status: 503 }
    );
  }

  const providedSecret = extractProvidedSecret(request);
  if (!verifySecretConstantTime(providedSecret, expectedSecret)) {
    return NextResponse.json(
      { ok: false, error: "Unauthorized" },
      { status: 401 }
    );
  }

  let requestedPaths: string[] = [...DEFAULT_REVALIDATE_PATHS];
  try {
    const contentType = request.headers.get("content-type") ?? "";
    if (contentType.includes("application/json")) {
      const body = (await request.json()) as { paths?: unknown };
      if (Array.isArray(body?.paths) && body.paths.length > 0) {
        const filtered = body.paths
          .filter((p): p is string => typeof p === "string")
          .map((p) => p.trim())
          .filter(isAllowedPath);
        if (filtered.length > 0) {
          requestedPaths = Array.from(new Set(filtered)).slice(0, 12);
        }
      }
    }
  } catch {
    // 允許空 body，使用預設路徑集合
  }

  for (const path of requestedPaths) {
    revalidatePath(path);
  }

  return NextResponse.json({
    ok: true,
    revalidated: requestedPaths,
    elapsedMs: Date.now() - startMs,
  });
}
