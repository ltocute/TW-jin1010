/**
 * TW-jin1010 — Edge Supabase PostgREST、Vercel On-Demand Revalidate 與盤中失聯告警模組
 * 零外部 SDK：直接使用原生 fetch() 與 service_role key 溝通，保留極致低 CPU 耗時。
 */

import type { FlashNewsRow } from "./dedup-scorer";

export interface EdgeNewsSecrets {
  SUPABASE_URL?: string;
  SUPABASE_SERVICE_ROLE_KEY?: string;
  GEMINI_API_KEY?: string;
  REVALIDATE_SECRET?: string;
  SITE_URL?: string;
  DISCORD_WEBHOOK_URL?: string;
  TELEGRAM_BOT_TOKEN?: string;
  TELEGRAM_CHAT_ID?: string;
  LINE_CHANNEL_ACCESS_TOKEN?: string;
  LINE_USER_ID?: string;
  ALERT_WEBHOOK_URL?: string;
}

export interface PendingAiDbRow {
  id: string;
  hash_id: string;
  published_at: string;
  title: string;
  content: string;
  source_name: string | null;
  source_url: string | null;
  category: string | null;
}

const TW_OFFSET_MS = 8 * 60 * 60 * 1000;

function supabaseHeaders(serviceKey: string, extra?: Record<string, string>): Record<string, string> {
  return {
    apikey: serviceKey,
    Authorization: `Bearer ${serviceKey}`,
    Accept: "application/json",
    "Content-Type": "application/json",
    ...extra,
  };
}

function cleanBaseUrl(raw?: string): string {
  return (raw || "").trim().replace(/\/+$/, "");
}

/**
 * 查詢最近 12 小時已發佈標題 + 候選 hash_id 是否已入庫（僅 2 個輕量 subrequests）
 */
export async function fetchRecentDedupeState(
  env: EdgeNewsSecrets,
  candidateHashes: string[],
  nowMs: number
): Promise<{ existingHashes: Set<string>; recentTitles: string[]; subrequests: number }> {
  const baseUrl = cleanBaseUrl(env.SUPABASE_URL);
  const serviceKey = (env.SUPABASE_SERVICE_ROLE_KEY || "").trim();
  if (!baseUrl || !serviceKey) {
    return { existingHashes: new Set(), recentTitles: [], subrequests: 0 };
  }

  const existingHashes = new Set<string>();
  const recentTitles: string[] = [];
  let subrequests = 0;

  const sinceIso = new Date(nowMs - 12 * 3600_000).toISOString();
  const recentUrl =
    `${baseUrl}/rest/v1/flash_news?select=title,hash_id` +
    `&published_at=gte.${encodeURIComponent(sinceIso)}` +
    `&order=published_at.desc&limit=40`;

  const uniqueHashes = Array.from(new Set(candidateHashes)).slice(0, 60);
  const hashCheckUrl =
    uniqueHashes.length > 0
      ? `${baseUrl}/rest/v1/flash_news?select=hash_id&hash_id=in.(${uniqueHashes
          .map((h) => `"${h.replace(/[^a-f0-9]/gi, "")}"`)
          .join(",")})`
      : null;

  const promises: Promise<void>[] = [];

  subrequests += 1;
  promises.push(
    fetch(recentUrl, {
      headers: supabaseHeaders(serviceKey),
      signal: AbortSignal.timeout(5000),
    })
      .then(async (r) => {
        if (!r.ok) {
          await r.body?.cancel();
          return;
        }
        const rows = (await r.json()) as { title?: string; hash_id?: string }[];
        for (const row of rows || []) {
          if (row.title) recentTitles.push(String(row.title).trim());
          if (row.hash_id) existingHashes.add(String(row.hash_id));
        }
      })
      .catch(() => {})
  );

  if (hashCheckUrl) {
    subrequests += 1;
    promises.push(
      fetch(hashCheckUrl, {
        headers: supabaseHeaders(serviceKey),
        signal: AbortSignal.timeout(5000),
      })
        .then(async (r) => {
          if (!r.ok) {
            await r.body?.cancel();
            return;
          }
          const rows = (await r.json()) as { hash_id?: string }[];
          for (const row of rows || []) {
            if (row.hash_id) existingHashes.add(String(row.hash_id));
          }
        })
        .catch(() => {})
    );
  }

  await Promise.all(promises);
  return { existingHashes, recentTitles, subrequests };
}

function stripOptionalColumns(rows: FlashNewsRow[]): Record<string, unknown>[] {
  return rows.map(({ ai_status: _a, sentiment_score: _s, ...rest }) => rest);
}

/**
 * 安全批次寫入 flash_news；若遠端尚未執行 add_ai_status.sql，自動移除選用欄位重試避免中斷。
 */
export async function upsertFlashNews(
  env: EdgeNewsSecrets,
  rows: FlashNewsRow[]
): Promise<{ written: number; subrequests: number; compatFallback: boolean }> {
  if (rows.length === 0) return { written: 0, subrequests: 0, compatFallback: false };

  const baseUrl = cleanBaseUrl(env.SUPABASE_URL);
  const serviceKey = (env.SUPABASE_SERVICE_ROLE_KEY || "").trim();
  if (!baseUrl || !serviceKey) {
    throw new Error("Missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY");
  }

  const endpoint = `${baseUrl}/rest/v1/flash_news?on_conflict=hash_id`;
  const headers = supabaseHeaders(serviceKey, {
    Prefer: "resolution=ignore-duplicates,return=minimal",
  });

  const resp = await fetch(endpoint, {
    method: "POST",
    headers,
    body: JSON.stringify(rows),
    signal: AbortSignal.timeout(6000),
  });

  if (resp.ok) {
    await resp.body?.cancel();
    return { written: rows.length, subrequests: 1, compatFallback: false };
  }

  const errText = (await resp.text()).slice(0, 300);
  const lower = errText.toLowerCase();
  if (lower.includes("pgrst204") || lower.includes("does not exist") || lower.includes("could not find")) {
    const resp2 = await fetch(endpoint, {
      method: "POST",
      headers,
      body: JSON.stringify(stripOptionalColumns(rows)),
      signal: AbortSignal.timeout(6000),
    });
    if (resp2.ok) {
      await resp2.body?.cancel();
      return { written: rows.length, subrequests: 2, compatFallback: true };
    }
    const errText2 = (await resp2.text()).slice(0, 300);
    throw new Error(`Supabase compat upsert failed (${resp2.status}): ${errText2}`);
  }

  throw new Error(`Supabase upsert failed (${resp.status}): ${errText}`);
}

export async function fetchPendingAiRows(
  env: EdgeNewsSecrets,
  limit = 5
): Promise<{ rows: PendingAiDbRow[]; subrequests: number }> {
  const baseUrl = cleanBaseUrl(env.SUPABASE_URL);
  const serviceKey = (env.SUPABASE_SERVICE_ROLE_KEY || "").trim();
  if (!baseUrl || !serviceKey) return { rows: [], subrequests: 0 };

  const url =
    `${baseUrl}/rest/v1/flash_news?select=id,hash_id,published_at,title,content,source_name,source_url,category` +
    `&ai_status=eq.pending_ai&order=published_at.asc&limit=${limit}`;

  try {
    const resp = await fetch(url, {
      headers: supabaseHeaders(serviceKey),
      signal: AbortSignal.timeout(5000),
    });
    if (!resp.ok) {
      await resp.body?.cancel();
      return { rows: [], subrequests: 1 };
    }
    const data = (await resp.json()) as PendingAiDbRow[];
    return { rows: Array.isArray(data) ? data : [], subrequests: 1 };
  } catch {
    return { rows: [], subrequests: 1 };
  }
}

export async function patchPendingAiRow(
  env: EdgeNewsSecrets,
  id: string,
  patch: Record<string, unknown>
): Promise<boolean> {
  const baseUrl = cleanBaseUrl(env.SUPABASE_URL);
  const serviceKey = (env.SUPABASE_SERVICE_ROLE_KEY || "").trim();
  if (!baseUrl || !serviceKey) return false;

  const url = `${baseUrl}/rest/v1/flash_news?id=eq.${encodeURIComponent(id)}`;
  try {
    const resp = await fetch(url, {
      method: "PATCH",
      headers: supabaseHeaders(serviceKey, { Prefer: "return=minimal" }),
      body: JSON.stringify(patch),
      signal: AbortSignal.timeout(5000),
    });
    await resp.body?.cancel();
    return resp.ok;
  } catch {
    return false;
  }
}

export async function triggerVercelRevalidate(
  env: EdgeNewsSecrets,
  paths: string[] = ["/", "/feed.xml", "/llms-full.txt"]
): Promise<{ ok: boolean; status: number }> {
  const siteUrl = cleanBaseUrl(env.SITE_URL || "https://tw-jin1010.vercel.app");
  const secret = (env.REVALIDATE_SECRET || "").trim();
  if (!siteUrl || !secret) return { ok: false, status: 0 };

  try {
    const resp = await fetch(`${siteUrl}/api/revalidate`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${secret}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ paths }),
      signal: AbortSignal.timeout(5000),
    });
    await resp.body?.cancel();
    return { ok: resp.ok, status: resp.status };
  } catch {
    return { ok: false, status: 0 };
  }
}

export function isTwTradingHours(nowMs: number): boolean {
  const tw = new Date(nowMs + TW_OFFSET_MS);
  const day = tw.getUTCDay();
  if (day === 0 || day === 6) return false;
  const mins = tw.getUTCHours() * 60 + tw.getUTCMinutes();
  return mins >= 9 * 60 && mins <= 13 * 60 + 30;
}

/**
 * 盤中失聯告警（台灣週一～五 09:00–13:30，超過 thresholdMinutes 無新資料即發 Webhook）
 */
export async function checkTradingDeadmanSwitch(
  env: EdgeNewsSecrets,
  nowMs: number,
  options?: { thresholdMinutes?: number; dryRun?: boolean }
): Promise<{ checked: boolean; stale: boolean; staleMinutes?: number }> {
  if (!isTwTradingHours(nowMs)) {
    return { checked: false, stale: false };
  }

  const baseUrl = cleanBaseUrl(env.SUPABASE_URL);
  const serviceKey = (env.SUPABASE_SERVICE_ROLE_KEY || "").trim();
  if (!baseUrl || !serviceKey) return { checked: false, stale: false };

  const thresholdMinutes = options?.thresholdMinutes ?? 15;
  let latestMs: number | null = null;
  let lastTitle = "(無資料)";
  let checkedCol = "created_at";

  for (const col of ["created_at", "published_at"] as const) {
    checkedCol = col;
    const url = `${baseUrl}/rest/v1/flash_news?select=${col},title&order=${col}.desc.nullslast&limit=1`;
    const resp = await fetch(url, {
      headers: supabaseHeaders(serviceKey),
      signal: AbortSignal.timeout(5000),
    });
    if (resp.status === 400 && col === "created_at") {
      await resp.body?.cancel();
      continue;
    }
    if (!resp.ok) {
      await resp.body?.cancel();
      return { checked: true, stale: false };
    }
    const rows = (await resp.json()) as Record<string, unknown>[];
    if (rows?.[0]?.[col]) {
      const parsed = Date.parse(String(rows[0][col]));
      if (!Number.isNaN(parsed)) {
        latestMs = parsed;
        lastTitle = String(rows[0].title ?? "").slice(0, 50);
        break;
      }
    }
  }

  const staleMinutes = latestMs !== null ? (nowMs - latestMs) / 60_000 : undefined;
  const isStale = staleMinutes === undefined || staleMinutes > thresholdMinutes;
  if (!isStale) {
    return { checked: true, stale: false, staleMinutes: Math.round(staleMinutes * 10) / 10 };
  }

  const message =
    `🚨【TW-Jin10 Edge 盤中失聯告警】\n` +
    `停滯時間：${staleMinutes !== undefined ? `${staleMinutes.toFixed(1)} 分鐘` : "查無資料"}（門檻 ${thresholdMinutes} 分鐘，欄位：${checkedCol}）\n` +
    `最新標題：${lastTitle}`;

  if (options?.dryRun) {
    console.warn(JSON.stringify({ level: "warn", event: "deadman_dry_run_alert", message }));
    return { checked: true, stale: true, staleMinutes };
  }

  const dispatches: Promise<unknown>[] = [];
  if (env.DISCORD_WEBHOOK_URL?.trim()) {
    dispatches.push(
      fetch(env.DISCORD_WEBHOOK_URL.trim(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: message }),
        signal: AbortSignal.timeout(5000),
      }).then((r) => r.body?.cancel())
    );
  }
  if (env.ALERT_WEBHOOK_URL?.trim() && env.ALERT_WEBHOOK_URL.trim() !== env.DISCORD_WEBHOOK_URL?.trim()) {
    dispatches.push(
      fetch(env.ALERT_WEBHOOK_URL.trim(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: message, text: message }),
        signal: AbortSignal.timeout(5000),
      }).then((r) => r.body?.cancel())
    );
  }
  if (env.TELEGRAM_BOT_TOKEN?.trim() && env.TELEGRAM_CHAT_ID?.trim()) {
    dispatches.push(
      fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN.trim()}/sendMessage`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chat_id: env.TELEGRAM_CHAT_ID.trim(), text: message }),
        signal: AbortSignal.timeout(5000),
      }).then((r) => r.body?.cancel())
    );
  }
  if (env.LINE_CHANNEL_ACCESS_TOKEN?.trim() && env.LINE_USER_ID?.trim()) {
    dispatches.push(
      fetch("https://api.line.me/v2/bot/message/push", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${env.LINE_CHANNEL_ACCESS_TOKEN.trim()}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          to: env.LINE_USER_ID.trim(),
          messages: [{ type: "text", text: message.slice(0, 4900) }],
        }),
        signal: AbortSignal.timeout(5000),
      }).then((r) => r.body?.cancel())
    );
  }

  await Promise.allSettled(dispatches);
  return { checked: true, stale: true, staleMinutes };
}
