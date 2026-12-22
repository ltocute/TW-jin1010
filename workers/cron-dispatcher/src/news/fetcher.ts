/**
 * TW-jin1010 — Phase 2 Step 2.1：Cloudflare Worker 分片串流 RSS 抓取與輕量解析器
 *
 * 設計紅線（Cloudflare Workers Free Tier）：
 * - Subrequests：單片上限 10 站（加上游 API 總計 <= 15，遠低於 50 上限）
 * - CPU Time：單站 ReadableStream 讀滿 48 KB 立即 reader.cancel()，嚴禁 response.text() 全量緩衝；
 *             零外部 XML DOM 套件，採輕量字串／正則抽取最新 max_entries 條目，壓在 1~4 ms CPU
 * - 來源清單：直接引用根目錄 shared/news-sources.json（與 Python 備援管線單一真相來源）
 */

import sharedConfig from "../../../../shared/news-sources.json";

export interface NewsSourceConfig {
  name: string;
  layer: string;
  tier: number;
  url: string;
  hint_category: "us_market" | "tw_stock" | "macro" | "mops" | "industry";
  require_gov_filter: boolean;
  max_entries: number;
}

export interface ParsedFeedItem {
  title: string;
  link: string;
  summary: string;
  publishedAtIso: string;
  sourceName: string;
  layer: string;
  hintCategory: NewsSourceConfig["hint_category"];
  forcedTags: string[];
}

export interface SourceFetchStat {
  name: string;
  layer: string;
  tier: number;
  status: "ok" | "304" | "http_error" | "timeout" | "parse_error";
  bytes: number;
  rawCount: number;
  keptCount: number;
  fetchMs: number;
  parseMs: number;
}

export interface ShardFetchResult {
  shardId: string;
  activeSources: number;
  totalSources: number;
  subrequests: number;
  totalBytes: number;
  http304Count: number;
  wallMs: number;
  cpuParseMs: number;
  items: ParsedFeedItem[];
  stats: SourceFetchStat[];
}

export const SHARED_NEWS_SOURCES = sharedConfig.news_sources as NewsSourceConfig[];
export const SHARED_BLUE_CHIP_CODES = new Set<string>(sharedConfig.tw_blue_chip_codes);
export const SHARED_GOV_KEYWORDS: readonly string[] = sharedConfig.gov_industry_keywords;

export const MAX_RSS_STREAM_BYTES = 49_152; // 48 KB 串流截斷上限
export const MAX_SUMMARY_CHARS = 120;
export const MAX_NEWS_AGE_HOURS = 8;
export const DEFAULT_FETCH_TIMEOUT_MS = 6_000;
export const MAX_SOURCES_PER_SHARD = 10;

const TW_OFFSET_MS = 8 * 60 * 60 * 1000;
const DEFAULT_USER_AGENT =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 TW-Jin10-Edge/2.0";

const GOV_KEYWORDS_LOWER = SHARED_GOV_KEYWORDS.map((kw) => kw.toLowerCase());

/**
 * 將 44 個 RSS 切為固定小分片（每片 <= 10 站），確保 Workers Free Tier 單次執行
 * Subrequests <= 15 且 CPU Time <= 5 ms。
 */
export function selectShardSources(
  nowMs: number,
  mode: "auto" | "tier0A" | "tier0B" | "tier1A" | "tier1B" | "tier2A" | "tier2B" | "all" = "auto"
): { shardId: string; sources: NewsSourceConfig[] } {
  if (mode === "all") {
    return { shardId: "all", sources: SHARED_NEWS_SOURCES };
  }

  const twDate = new Date(nowMs + TW_OFFSET_MS);
  const twDay = twDate.getUTCDay(); // 0=Sun ... 4=Thu ... 6=Sat
  const twHour = twDate.getUTCHours();
  const twMin = twDate.getUTCMinutes();

  const tier0 = SHARED_NEWS_SOURCES.filter((s) => s.tier === 0);
  const tier1 = SHARED_NEWS_SOURCES.filter((s) => s.tier === 1);
  const tier2 = SHARED_NEWS_SOURCES.filter((s) => {
    if (s.tier !== 2) return false;
    if (s.name === "行政院院會") {
      return twDay === 4 && twHour >= 11 && twHour <= 18;
    }
    return true;
  });

  const splitHalf = <T>(arr: T[]): [T[], T[]] => {
    const mid = Math.ceil(arr.length / 2);
    return [arr.slice(0, mid), arr.slice(mid)];
  };

  const [t0A, t0B] = splitHalf(tier0); // 6 + 6
  const [t1A, t1B] = splitHalf(tier1); // 9 + 9
  const [t2A, t2B] = splitHalf(tier2); // ~7 + ~6

  if (mode === "tier0A") return { shardId: "tier0A", sources: t0A };
  if (mode === "tier0B") return { shardId: "tier0B", sources: t0B };
  if (mode === "tier1A") return { shardId: "tier1A", sources: t1A };
  if (mode === "tier1B") return { shardId: "tier1B", sources: t1B };
  if (mode === "tier2A") return { shardId: "tier2A", sources: t2A };
  if (mode === "tier2B") return { shardId: "tier2B", sources: t2B };

  // auto 排程分片（搭配 */2 * * * *）：
  // - :00 / :30 -> tier1A；:02 / :32 -> tier1B
  // - :04 -> tier2A；:06 -> tier2B
  // - 其餘每 2 分鐘輪流跑 tier0A (6站) / tier0B (6站)
  const slot = Math.floor(twMin / 2);
  if (twMin < 2 || (twMin >= 30 && twMin < 32)) {
    return { shardId: "tier1A", sources: t1A.slice(0, MAX_SOURCES_PER_SHARD) };
  }
  if ((twMin >= 2 && twMin < 4) || (twMin >= 32 && twMin < 34)) {
    return { shardId: "tier1B", sources: t1B.slice(0, MAX_SOURCES_PER_SHARD) };
  }
  if (twMin >= 4 && twMin < 6) {
    return { shardId: "tier2A", sources: t2A.slice(0, MAX_SOURCES_PER_SHARD) };
  }
  if (twMin >= 6 && twMin < 8) {
    return { shardId: "tier2B", sources: t2B.slice(0, MAX_SOURCES_PER_SHARD) };
  }
  return slot % 2 === 0
    ? { shardId: "tier0A", sources: t0A }
    : { shardId: "tier0B", sources: t0B };
}

/** 串流讀取 Response body，最多讀 maxBytes 即立即 cancel() 釋放連線與記憶體 */
export async function readStreamCapped(
  body: ReadableStream<Uint8Array> | null,
  maxBytes: number = MAX_RSS_STREAM_BYTES
): Promise<{ text: string; bytes: number }> {
  if (!body) return { text: "", bytes: 0 };

  const reader = body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;

  try {
    while (total < maxBytes) {
      const { done, value } = await reader.read();
      if (done || !value) break;
      const remaining = maxBytes - total;
      if (value.byteLength > remaining) {
        chunks.push(value.subarray(0, remaining));
        total += remaining;
        await reader.cancel();
        break;
      }
      chunks.push(value);
      total += value.byteLength;
    }
  } finally {
    reader.releaseLock();
  }

  const merged = new Uint8Array(total);
  let offset = 0;
  for (const ch of chunks) {
    merged.set(ch, offset);
    offset += ch.byteLength;
  }
  const text = new TextDecoder("utf-8", { fatal: false }).decode(merged);
  return { text, bytes: total };
}

function decodeXmlEntities(input: string): string {
  return input
    .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1")
    .replace(/&#x([0-9a-fA-F]+);/g, (_, hex: string) => {
      const cp = Number.parseInt(hex, 16);
      return Number.isFinite(cp) ? String.fromCodePoint(cp) : "";
    })
    .replace(/&#(\d+);/g, (_, dec: string) => {
      const cp = Number.parseInt(dec, 10);
      return Number.isFinite(cp) ? String.fromCodePoint(cp) : "";
    })
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&nbsp;/g, " ");
}

function stripHtmlTags(input: string): string {
  const decoded = decodeXmlEntities(input);
  // 若原文有雙重編碼（如 &lt;a href=...&gt;），再做一次標籤去除
  const stripped = decoded.replace(/<[^>]+>/g, " ");
  return decodeXmlEntities(stripped).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
}

function extractTagText(block: string, tagNames: readonly string[]): string {
  for (const tag of tagNames) {
    const escaped = tag.replace(":", "\\:");
    const re = new RegExp(`<${escaped}(?:\\s[^>]*)?>([\\s\\S]*?)<\\/${escaped}>`, "i");
    const m = re.exec(block);
    if (m && m[1]) {
      return m[1].trim();
    }
  }
  return "";
}

function extractAtomLink(block: string): string {
  // 優先取 rel="alternate" 或無 rel 屬性之 <link href="..."/>
  const attrRe = /<link\b([^>]*?)\/?>/gi;
  let fallback = "";
  let m: RegExpExecArray | null;
  while ((m = attrRe.exec(block)) !== null) {
    const attrs = m[1] || "";
    const hrefMatch = /\bhref\s*=\s*["']([^"']+)["']/i.exec(attrs);
    if (!hrefMatch) continue;
    const href = decodeXmlEntities(hrefMatch[1]).trim();
    const relMatch = /\brel\s*=\s*["']([^"']+)["']/i.exec(attrs);
    if (!relMatch || relMatch[1].toLowerCase() === "alternate") {
      return href;
    }
    if (!fallback) fallback = href;
  }
  return fallback;
}

function formatIsoTaiwan(ms: number): string {
  const tw = new Date(ms + TW_OFFSET_MS);
  const yyyy = tw.getUTCFullYear();
  const mm = String(tw.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(tw.getUTCDate()).padStart(2, "0");
  const hh = String(tw.getUTCHours()).padStart(2, "0");
  const mi = String(tw.getUTCMinutes()).padStart(2, "0");
  const ss = String(tw.getUTCSeconds()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}T${hh}:${mi}:${ss}+08:00`;
}

function parseEntryTimestampMs(rawDate: string, fallbackMs: number): number {
  if (!rawDate) return fallbackMs;
  const cleaned = decodeXmlEntities(rawDate).trim();
  const parsed = Date.parse(cleaned);
  if (!Number.isNaN(parsed)) return parsed;
  return fallbackMs;
}

function isWithinFreshnessWindow(entryMs: number, nowMs: number): boolean {
  const ageMs = nowMs - entryMs;
  return ageMs >= -2 * 3600_000 && ageMs <= MAX_NEWS_AGE_HOURS * 3600_000;
}

function matchesGovKeywords(text: string): boolean {
  const lowered = text.toLowerCase();
  return GOV_KEYWORDS_LOWER.some((kw) => lowered.includes(kw));
}

export interface RawXmlEntry {
  title: string;
  link: string;
  summary: string;
  publishedMs: number;
}

/**
 * 輕量 RSS 2.0 / Atom XML 抽取器（零外部相依，專為 48 KB 串流截斷優化）。
 * 只掃描前 maxEntries 筆 <item> 或 <entry>，避免無意義的全文解析開銷。
 */
export function parseFeedXml(
  xml: string,
  maxEntries: number,
  nowMs: number = Date.now()
): RawXmlEntry[] {
  if (!xml) return [];

  const entries: RawXmlEntry[] = [];
  const isAtom = /<entry[\s>]/i.test(xml) && !/<item[\s>]/i.test(xml);
  const blockRe = isAtom
    ? /<entry(?:\s[^>]*)?>([\s\S]*?)<\/entry>/gi
    : /<item(?:\s[^>]*)?>([\s\S]*?)<\/item>/gi;

  let match: RegExpExecArray | null;
  while ((match = blockRe.exec(xml)) !== null && entries.length < maxEntries) {
    const block = match[1];
    const title = stripHtmlTags(extractTagText(block, ["title"]));
    let link = isAtom
      ? extractAtomLink(block)
      : decodeXmlEntities(extractTagText(block, ["link"])).trim();
    if (!link) {
      link = extractAtomLink(block) || decodeXmlEntities(extractTagText(block, ["guid"])).trim();
    }
    const summaryRaw = extractTagText(block, ["description", "summary", "content:encoded", "content"]);
    const summary = stripHtmlTags(summaryRaw).slice(0, MAX_SUMMARY_CHARS);
    const rawDate = extractTagText(block, ["pubDate", "published", "updated", "dc:date"]);
    const publishedMs = parseEntryTimestampMs(rawDate, nowMs);

    if (title && link) {
      entries.push({ title, link, summary, publishedMs });
    }
  }

  return entries;
}

/**
 * 併發執行單一分片抓取，回傳解析後的快訊與詳細效能指標（CPU parse ms / wall ms / bytes / subrequests）。
 */
export async function fetchNewsShard(
  sources: NewsSourceConfig[],
  shardId: string,
  options?: {
    nowMs?: number;
    maxBytes?: number;
    timeoutMs?: number;
    etagMap?: Record<string, { etag?: string; lastModified?: string }>;
  }
): Promise<ShardFetchResult> {
  const nowMs = options?.nowMs ?? Date.now();
  const maxBytes = options?.maxBytes ?? MAX_RSS_STREAM_BYTES;
  const timeoutMs = options?.timeoutMs ?? DEFAULT_FETCH_TIMEOUT_MS;
  const etagMap = options?.etagMap;

  const wallStart = performance.now();

  const tasks = sources.map(async (src): Promise<{
    items: ParsedFeedItem[];
    stat: SourceFetchStat;
  }> => {
    const t0 = performance.now();
    const headers: Record<string, string> = {
      "User-Agent": DEFAULT_USER_AGENT,
      "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
      Accept: "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
    };

    const cached = etagMap?.[src.url];
    if (cached?.etag) headers["If-None-Match"] = cached.etag;
    if (cached?.lastModified) headers["If-Modified-Since"] = cached.lastModified;

    let xml = "";
    let bytes = 0;

    try {
      const resp = await fetch(src.url, {
        headers,
        signal: AbortSignal.timeout(timeoutMs),
      });

      if (resp.status === 304) {
        await resp.body?.cancel();
        return {
          items: [],
          stat: {
            name: src.name,
            layer: src.layer,
            tier: src.tier,
            status: "304",
            bytes: 0,
            rawCount: 0,
            keptCount: 0,
            fetchMs: round2(performance.now() - t0),
            parseMs: 0,
          },
        };
      }

      if (!resp.ok) {
        await resp.body?.cancel();
        return {
          items: [],
          stat: {
            name: src.name,
            layer: src.layer,
            tier: src.tier,
            status: "http_error",
            bytes: 0,
            rawCount: 0,
            keptCount: 0,
            fetchMs: round2(performance.now() - t0),
            parseMs: 0,
          },
        };
      }

      const streamed = await readStreamCapped(resp.body, maxBytes);
      xml = streamed.text;
      bytes = streamed.bytes;

      if (etagMap) {
        const etag = resp.headers.get("ETag") ?? undefined;
        const lastModified = resp.headers.get("Last-Modified") ?? undefined;
        if (etag || lastModified) {
          etagMap[src.url] = { etag, lastModified };
        }
      }
    } catch (err) {
      const isTimeout = err instanceof Error && err.name === "TimeoutError";
      return {
        items: [],
        stat: {
          name: src.name,
          layer: src.layer,
          tier: src.tier,
          status: isTimeout ? "timeout" : "http_error",
          bytes: 0,
          rawCount: 0,
          keptCount: 0,
          fetchMs: round2(performance.now() - t0),
          parseMs: 0,
        },
      };
    }

    const fetchMs = round2(performance.now() - t0);
    const p0 = performance.now();
    try {
      const rawEntries = parseFeedXml(xml, src.max_entries, nowMs);
      const items: ParsedFeedItem[] = [];
      for (const entry of rawEntries) {
        if (!isWithinFreshnessWindow(entry.publishedMs, nowMs)) continue;
        if (src.require_gov_filter && !matchesGovKeywords(`${entry.title} ${entry.summary}`)) {
          continue;
        }
        items.push({
          title: entry.title,
          link: entry.link,
          summary: entry.summary,
          publishedAtIso: formatIsoTaiwan(entry.publishedMs),
          sourceName: src.name,
          layer: src.layer,
          hintCategory: src.hint_category,
          forcedTags: src.require_gov_filter ? ["政策", src.name] : [],
        });
      }
      const parseMs = round2(performance.now() - p0);
      return {
        items,
        stat: {
          name: src.name,
          layer: src.layer,
          tier: src.tier,
          status: "ok",
          bytes,
          rawCount: rawEntries.length,
          keptCount: items.length,
          fetchMs,
          parseMs,
        },
      };
    } catch {
      return {
        items: [],
        stat: {
          name: src.name,
          layer: src.layer,
          tier: src.tier,
          status: "parse_error",
          bytes,
          rawCount: 0,
          keptCount: 0,
          fetchMs,
          parseMs: round2(performance.now() - p0),
        },
      };
    }
  });

  const settled = await Promise.all(tasks);
  const allItems: ParsedFeedItem[] = [];
  const allStats: SourceFetchStat[] = [];
  let totalBytes = 0;
  let http304Count = 0;
  let cpuParseMs = 0;

  for (const r of settled) {
    allItems.push(...r.items);
    allStats.push(r.stat);
    totalBytes += r.stat.bytes;
    if (r.stat.status === "304") http304Count += 1;
    cpuParseMs += r.stat.parseMs;
  }

  return {
    shardId,
    activeSources: sources.length,
    totalSources: SHARED_NEWS_SOURCES.length,
    subrequests: sources.length,
    totalBytes,
    http304Count,
    wallMs: round2(performance.now() - wallStart),
    cpuParseMs: round2(cpuParseMs),
    items: allItems,
    stats: allStats,
  };
}

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}
