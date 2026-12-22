/**
 * TW-jin1010 — Edge 雙層去重、跨來源共鳴預打分、合規詞過濾與本地規則萃取
 * 雜湊規則與 Python scripts/fetch_news.py 完全對齊，確保兩條管線寫入同一 Supabase 不重複。
 */

import { SHARED_BLUE_CHIP_CODES, type ParsedFeedItem } from "./fetcher";

export interface EnrichedCandidate extends ParsedFeedItem {
  hashId: string;
  stockCode?: string;
  forcedImportance?: number;
  resonanceCount: number;
  priorityScore: number;
}

export interface DedupStats {
  layer1HashDupes: number;
  layer2SimDupes: number;
  uniqueAfterDedup: number;
}

export interface FlashNewsRow {
  hash_id: string;
  published_at: string;
  title: string;
  content: string;
  tw_impact: string;
  importance: number;
  sentiment: "bullish" | "bearish" | "neutral";
  sentiment_score: number;
  tags: string[];
  category: "us_market" | "tw_stock" | "macro" | "mops" | "industry";
  source_name: string;
  source_url: string;
  slug: string | null;
  ai_status: "completed" | "pending_ai";
}

const TRACKING_PARAMS = new Set([
  "fbclid",
  "gclid",
  "dclid",
  "ref",
  "from",
  "source",
  "ocid",
  "mc_cid",
  "mc_eid",
]);

const FORBIDDEN_ADVISORY_TERMS = [
  "建議買進",
  "建議賣出",
  "目標價",
  "抄底",
  "必漲",
  "穩賺",
];

const LOCAL_STOCK_KEYWORD_MAP: readonly [string, string][] = [
  ["台積電", "2330"],
  ["tsmc", "2330"],
  ["鴻海", "2317"],
  ["聯發科", "2454"],
  ["廣達", "2382"],
  ["台達電", "2308"],
  ["緯創", "3231"],
  ["緯穎", "6669"],
  ["大立光", "3008"],
  ["聯電", "2303"],
  ["日月光", "3711"],
  ["長榮", "2603"],
  ["陽明", "2609"],
  ["萬海", "2615"],
  ["富邦金", "2881"],
  ["國泰金", "2882"],
  ["中信金", "2891"],
  ["兆豐金", "2886"],
  ["中華電", "2412"],
  ["奇鋐", "3017"],
  ["華碩", "2357"],
  ["技嘉", "2376"],
  ["瑞昱", "2379"],
  ["智邦", "2345"],
  ["聯詠", "3034"],
  ["欣興", "3037"],
  ["世芯", "3661"],
  ["南亞科", "2408"],
  ["群聯", "8299"],
  ["世界先進", "5347"],
  ["環球晶", "6488"],
  ["輝達", "NVDA"],
  ["nvidia", "NVDA"],
  ["美光", "MU"],
  ["micron", "MU"],
  ["超微", "AMD"],
  ["博通", "AVGO"],
  ["蘋果", "AAPL"],
  ["apple", "AAPL"],
  ["艾司摩爾", "ASML"],
  ["asml", "ASML"],
  ["英特爾", "INTC"],
  ["高通", "QCOM"],
  ["微軟", "MSFT"],
];

const LOCAL_THEME_KEYWORD_MAP: readonly [string, string][] = [
  ["cowos", "先進封裝"],
  ["先進封裝", "先進封裝"],
  ["半導體", "半導體"],
  ["晶圓", "半導體"],
  ["晶片", "半導體"],
  ["ai伺服器", "AI伺服器"],
  ["gb200", "AI伺服器"],
  ["伺服器", "AI伺服器"],
  ["液冷", "散熱"],
  ["散熱", "散熱"],
  ["hbm", "記憶體"],
  ["dram", "記憶體"],
  ["nand", "記憶體"],
  ["記憶體", "記憶體"],
  ["關稅", "關稅貿易"],
  ["出口管制", "出口管制"],
  ["制裁", "關稅貿易"],
  ["聯準會", "Fed利率"],
  ["fomc", "Fed利率"],
  ["降息", "Fed利率"],
  ["升息", "Fed利率"],
  ["央行", "央行政策"],
  ["cpi", "通膨數據"],
  ["pce", "通膨數據"],
  ["非農", "美國就業"],
  ["匯率", "匯率美債"],
  ["新台幣", "匯率美債"],
  ["殖利率", "匯率美債"],
  ["航運", "航運"],
  ["運價", "航運"],
  ["scfi", "航運"],
  ["重電", "重電能源"],
  ["電力", "重電能源"],
  ["電價", "重電能源"],
  ["軍工", "軍工"],
  ["處置", "處置股"],
  ["重訊", "重訊"],
  ["外資", "外資動向"],
  ["法說", "法說會"],
];

const POSITIVE_TERMS = [
  "上調",
  "優於預期",
  "新高",
  "成長",
  "擴產",
  "放量",
  "勁揚",
  "大漲",
  "受惠",
  "年增",
  "季增",
  "追加訂單",
];

const NEGATIVE_TERMS = [
  "下修",
  "低於預期",
  "下滑",
  "承壓",
  "警示",
  "衰退",
  "大跌",
  "重挫",
  "制裁",
  "關稅提高",
  "年減",
  "虧損",
  "處置",
];

const CORE_US_CODES = new Set(["NVDA", "TSM", "MU", "AAPL", "AMD", "AVGO", "ASML"]);
const STOP_WORDS = new Set(["tw", "us", "the", "and", "for", "with", "from"]);

export function enforceComplianceText(text: string): string {
  let result = text;
  for (const term of FORBIDDEN_ADVISORY_TERMS) {
    if (result.includes(term)) {
      result = result.split(term).join("市場關注");
    }
  }
  return result;
}

export function slugifyAscii(text: string, datePrefix: string, fallbackSuffix: string): string {
  let cleaned = (text || "")
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, "-")
    .replace(/-{2,}/g, "-")
    .replace(/^-+|-+$/g, "");
  if (!cleaned) {
    cleaned = `flash-${fallbackSuffix.slice(0, 8)}`;
  }
  if (!/^\d{4}-\d{2}-\d{2}-/.test(cleaned)) {
    cleaned = `${datePrefix}-${cleaned}`;
  }
  return cleaned.slice(0, 80).replace(/-+$/, "");
}

export function normalizeUrl(sourceUrl: string): string {
  const raw = (sourceUrl || "").trim();
  if (!raw) return "";
  try {
    const u = new URL(raw);
    const params: [string, string][] = [];
    u.searchParams.forEach((v, k) => {
      const kl = k.toLowerCase();
      if (!kl.startsWith("utm_") && !TRACKING_PARAMS.has(kl)) {
        params.push([k, v]);
      }
    });
    params.sort((a, b) => (a[0] === b[0] ? a[1].localeCompare(b[1]) : a[0].localeCompare(b[0])));
    const qs = new URLSearchParams(params).toString();
    const path = u.pathname.replace(/\/+$/, "") || "/";
    return `${u.protocol.toLowerCase()}//${u.host.toLowerCase()}${path}${qs ? `?${qs}` : ""}`;
  } catch {
    return raw.toLowerCase().replace(/\/+$/, "");
  }
}

export function normalizeTitle(title: string): string {
  return (title || "")
    .normalize("NFKC")
    .replace(/【[^】]*】|\[[^\]]*\]/g, " ")
    .replace(/\s*[-|｜–—]\s*[^-|｜–—]{1,14}$/, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}

export async function makeHashId(sourceUrl: string, title: string): Promise<string> {
  const raw = `${normalizeUrl(sourceUrl)}|${normalizeTitle(title)}`;
  const bytes = new TextEncoder().encode(raw);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const arr = new Uint8Array(digest);
  let hex = "";
  for (let i = 0; i < arr.length; i++) {
    hex += arr[i].toString(16).padStart(2, "0");
  }
  return hex;
}

export function titleFeatureTokens(title: string): Set<string> {
  const normalized = normalizeTitle(title);
  const tokens = new Set<string>();
  const cjk = normalized.match(/[\u4e00-\u9fff]/g) ?? [];
  for (let i = 0; i < cjk.length - 1; i++) {
    tokens.add(cjk[i] + cjk[i + 1]);
  }
  const words = normalized.match(/[a-z0-9]{2,}/g) ?? [];
  for (const w of words) {
    if (!STOP_WORDS.has(w)) tokens.add(w);
  }
  return tokens;
}

export function isSimilarTitle(
  titleA: string,
  titleB: string,
  overlapThreshold = 0.45,
  jaccardThreshold = 0.30
): boolean {
  const a = titleFeatureTokens(titleA);
  const b = titleFeatureTokens(titleB);
  if (a.size < 2 || b.size < 2) return false;

  let inter = 0;
  for (const tok of a) {
    if (b.has(tok)) inter += 1;
  }
  if (inter < 3) return false;

  const minSize = Math.min(a.size, b.size);
  const unionSize = a.size + b.size - inter;
  return inter / minSize >= overlapThreshold || inter / unionSize >= jaccardThreshold;
}

export function extractRuleBasedMetadata(
  text: string,
  baseStockCode?: string
): {
  stockCodes: string[];
  themeTags: string[];
  sentiment: "bullish" | "bearish" | "neutral";
  sentimentScore: number;
} {
  const raw = text || "";
  const lowered = raw.toLowerCase();

  const stockCodes: string[] = [];
  if (baseStockCode) stockCodes.push(baseStockCode.trim().toUpperCase());

  const fourDigitMatches = raw.match(/(?<!\d)\d{4}(?!\d)/g) ?? [];
  for (const code of fourDigitMatches) {
    if (SHARED_BLUE_CHIP_CODES.has(code) && !stockCodes.includes(code)) {
      stockCodes.push(code);
    }
  }
  for (const [kw, code] of LOCAL_STOCK_KEYWORD_MAP) {
    if (lowered.includes(kw.toLowerCase()) && !stockCodes.includes(code)) {
      stockCodes.push(code);
    }
  }

  const themeTags: string[] = [];
  for (const [kw, tag] of LOCAL_THEME_KEYWORD_MAP) {
    if (lowered.includes(kw.toLowerCase()) && !themeTags.includes(tag)) {
      themeTags.push(tag);
    }
  }

  let pos = 0;
  let neg = 0;
  for (const kw of POSITIVE_TERMS) if (raw.includes(kw)) pos += 1;
  for (const kw of NEGATIVE_TERMS) if (raw.includes(kw)) neg += 1;

  const rawScore = Math.max(-0.8, Math.min(0.8, Math.round((pos - neg) * 25) / 100));
  const sentiment =
    rawScore >= 0.25 ? "bullish" : rawScore <= -0.25 ? "bearish" : "neutral";

  return {
    stockCodes: stockCodes.slice(0, 5),
    themeTags: themeTags.slice(0, 4),
    sentiment,
    sentimentScore: rawScore,
  };
}

export function scoreCandidate(item: EnrichedCandidate, nowMs: number): number {
  const meta = extractRuleBasedMetadata(`${item.title} ${item.summary}`, item.stockCode);
  let score = 0;

  score += Math.min(3, Math.max(0, item.resonanceCount - 1)) * 4.0;

  let blueHits = 0;
  for (const c of meta.stockCodes) {
    if (SHARED_BLUE_CHIP_CODES.has(c) || CORE_US_CODES.has(c)) blueHits += 1;
  }
  score += Math.min(3, blueHits) * 3.0;
  score += Math.min(3, meta.themeTags.length) * 1.5;

  if (item.layer === "官方重訊與處置") score += 3.5;
  if (item.forcedImportance && item.forcedImportance >= 3) score += 2.0;

  const pubMs = Date.parse(item.publishedAtIso);
  if (!Number.isNaN(pubMs)) {
    const ageHours = Math.max(0, (nowMs - pubMs) / 3600_000);
    if (ageHours <= 1) score += 2.5;
    else if (ageHours <= 3) score += 1.5;
    else if (ageHours <= 6) score += 0.5;
  }

  return Math.round(score * 100) / 100;
}

export async function deduplicateAndScoreCandidates(
  rawItems: ParsedFeedItem[],
  options: {
    existingHashes: Set<string>;
    existingTitles: string[];
    limit?: number;
    maxPerSource?: number;
    nowMs?: number;
  }
): Promise<{ selected: EnrichedCandidate[]; stats: DedupStats }> {
  const limit = options.limit ?? 6;
  const maxPerSource = options.maxPerSource ?? 2;
  const nowMs = options.nowMs ?? Date.now();

  const hashed = await Promise.all(
    rawItems.map(async (item) => ({
      ...item,
      hashId: await makeHashId(item.link, item.title),
      resonanceCount: 1,
      priorityScore: 0,
    }))
  );

  const unique: EnrichedCandidate[] = [];
  const uniqueSources: Set<string>[] = [];
  const seenHashes = new Set<string>();
  let layer1HashDupes = 0;
  let layer2SimDupes = 0;

  for (const item of hashed) {
    if (options.existingHashes.has(item.hashId) || seenHashes.has(item.hashId)) {
      layer1HashDupes += 1;
      continue;
    }

    if (options.existingTitles.some((t) => isSimilarTitle(item.title, t))) {
      layer2SimDupes += 1;
      continue;
    }

    let matchedIdx = -1;
    for (let i = 0; i < unique.length; i++) {
      if (isSimilarTitle(item.title, unique[i].title)) {
        matchedIdx = i;
        break;
      }
    }
    if (matchedIdx !== -1) {
      layer2SimDupes += 1;
      if (!uniqueSources[matchedIdx].has(item.sourceName)) {
        uniqueSources[matchedIdx].add(item.sourceName);
        unique[matchedIdx].resonanceCount += 1;
      }
      continue;
    }

    seenHashes.add(item.hashId);
    unique.push(item);
    uniqueSources.push(new Set([item.sourceName]));
  }

  for (const item of unique) {
    item.priorityScore = scoreCandidate(item, nowMs);
  }

  unique.sort((a, b) => {
    if (b.priorityScore !== a.priorityScore) return b.priorityScore - a.priorityScore;
    return b.publishedAtIso.localeCompare(a.publishedAtIso);
  });

  const selected: EnrichedCandidate[] = [];
  const srcCounts = new Map<string, number>();
  for (const item of unique) {
    if (selected.length >= limit) break;
    const count = srcCounts.get(item.sourceName) ?? 0;
    if (count >= maxPerSource) continue;
    srcCounts.set(item.sourceName, count + 1);
    selected.push(item);
  }

  return {
    selected,
    stats: {
      layer1HashDupes,
      layer2SimDupes,
      uniqueAfterDedup: unique.length,
    },
  };
}

export function buildFallbackRows(candidates: EnrichedCandidate[], maxRows = 5): FlashNewsRow[] {
  const rows: FlashNewsRow[] = [];
  for (const raw of candidates) {
    if (rows.length >= maxRows) break;
    if (!/[\u4e00-\u9fff]/.test(raw.title)) continue;

    const extracted = extractRuleBasedMetadata(`${raw.title} ${raw.summary}`, raw.stockCode);
    const content = raw.summary.length >= 15 ? raw.summary : raw.title;

    let importance = raw.forcedImportance ?? 2;
    if (!raw.forcedImportance) {
      if (
        (raw.stockCode && SHARED_BLUE_CHIP_CODES.has(raw.stockCode)) ||
        extracted.stockCodes.some((c) => SHARED_BLUE_CHIP_CODES.has(c))
      ) {
        importance = 3;
      }
    }

    const tags: string[] = [];
    for (const t of [...extracted.stockCodes, ...raw.forcedTags, ...extracted.themeTags]) {
      if (t && !tags.includes(t)) tags.push(t);
    }
    if (tags.length === 0) tags.push(raw.sourceName);

    const category = raw.layer === "政府政策" ? "macro" : raw.hintCategory;

    rows.push({
      hash_id: raw.hashId,
      published_at: raw.publishedAtIso,
      title: enforceComplianceText(raw.title.slice(0, 60)),
      content: enforceComplianceText(content),
      tw_impact:
        "本則為 AI 限流／超時降級期間之規則式摘要（待補跑 AI 解讀），僅供市場動態參考。",
      importance,
      sentiment: extracted.sentiment,
      sentiment_score: extracted.sentimentScore,
      tags: tags.slice(0, 6),
      category,
      source_name: raw.sourceName,
      source_url: raw.link,
      slug: null,
      ai_status: "pending_ai",
    });
  }
  return rows;
}
