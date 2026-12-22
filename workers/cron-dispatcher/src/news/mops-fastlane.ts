/**
 * TW-jin1010 — 盤中 TWSE / TPEx 官方重訊 0 秒快速通道 (MOPS Fast-Lane)
 *
 * 原理：官方重訊本身即為高度結構化 JSON（公司代號、名稱、主旨、日期齊全），
 * 不需等 Gemini 即可在 <3 秒內經兩段式降噪過濾並以規則格式寫入 Supabase（ai_status='pending_ai'），
 * 讓前端即時響鈴；後續再由輕量 pending_ai 補跑機制補齊 AI 台股連動解讀。
 */

import { SHARED_BLUE_CHIP_CODES } from "./fetcher";
import {
  enforceComplianceText,
  extractRuleBasedMetadata,
  makeHashId,
  type FlashNewsRow,
} from "./dedup-scorer";

const TWSE_MOPS_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L";
const TPEX_MOPS_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O";
const TW_OFFSET_MS = 8 * 60 * 60 * 1000;

const MOPS_BLACKLIST = [
  "背書保證",
  "資金貸與",
  "董事會召開",
  "召開董事會",
  "董事會日期",
  "稽核主管",
  "會計主管",
  "財務主管",
  "公司治理主管",
  "發言人異動",
  "代理發言人",
  "股東會紀念品",
  "變更股務代理",
];

const MOPS_HIGH_IMPACT = [
  "自結",
  "財報",
  "eps",
  "股利",
  "配息",
  "併購",
  "庫藏股",
  "減資",
  "增資",
  "擴廠",
  "資本支出",
  "處置",
  "暫停交易",
  "澄清媒體",
];

export function shouldRunMopsFastLane(nowMs: number): boolean {
  const tw = new Date(nowMs + TW_OFFSET_MS);
  const day = tw.getUTCDay();
  const hour = tw.getUTCHours();
  const min = tw.getUTCMinutes();
  // 週一至五 07:30–19:30 盤中／盤後高峰每次檢查；其餘時段不耗費 subrequests
  if (day === 0 || day === 6) return false;
  if (hour === 7 && min < 30) return false;
  return hour >= 7 && hour <= 19;
}

export function parseRocDateTimeIso(dateStr: string, timeStr: string, fallbackMs: number): string {
  const digits = (dateStr || "").replace(/\D/g, "");
  let year = 0;
  let month = 0;
  let day = 0;

  if (digits.length === 8) {
    year = Number(digits.slice(0, 4));
    month = Number(digits.slice(4, 6));
    day = Number(digits.slice(6, 8));
  } else if (digits.length === 7) {
    year = Number(digits.slice(0, 3)) + 1911;
    month = Number(digits.slice(3, 5));
    day = Number(digits.slice(5, 7));
  } else if (digits.length === 6) {
    year = Number(digits.slice(0, 2)) + 1911;
    month = Number(digits.slice(2, 4));
    day = Number(digits.slice(4, 6));
  }

  if (year < 2000 || month < 1 || month > 12 || day < 1 || day > 31) {
    return formatTwIso(fallbackMs);
  }

  const tDigits = (timeStr || "").replace(/\D/g, "").padStart(6, "0");
  const hh = Math.min(23, Number(tDigits.slice(0, 2)) || 0);
  const mi = Math.min(59, Number(tDigits.slice(2, 4)) || 0);
  const ss = Math.min(59, Number(tDigits.slice(4, 6)) || 0);

  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}T${String(hh).padStart(2, "0")}:${String(mi).padStart(2, "0")}:${String(ss).padStart(2, "0")}+08:00`;
}

function formatTwIso(ms: number): string {
  const tw = new Date(ms + TW_OFFSET_MS);
  return (
    `${tw.getUTCFullYear()}-${String(tw.getUTCMonth() + 1).padStart(2, "0")}-${String(tw.getUTCDate()).padStart(2, "0")}` +
    `T${String(tw.getUTCHours()).padStart(2, "0")}:${String(tw.getUTCMinutes()).padStart(2, "0")}:${String(tw.getUTCSeconds()).padStart(2, "0")}+08:00`
  );
}

function pickField(rec: Record<string, unknown>, keys: readonly string[]): string {
  for (const key of keys) {
    const val = rec[key];
    if (val !== undefined && val !== null) {
      const s = String(val).replace(/\s+/g, " ").trim();
      if (s) return s;
    }
  }
  return "";
}

export async function fetchMopsFastLaneRows(
  nowMs: number,
  existingHashes: Set<string>,
  maxRows = 3
): Promise<{ rows: FlashNewsRow[]; subrequests: number; scanned: number }> {
  const endpoints: readonly ["TWSE" | "TPEx", string][] = [
    ["TWSE", TWSE_MOPS_URL],
    ["TPEx", TPEX_MOPS_URL],
  ];

  const scored: { score: number; publishedAt: string; row: FlashNewsRow }[] = [];
  let scanned = 0;

  await Promise.all(
    endpoints.map(async ([market, url]) => {
      try {
        const resp = await fetch(url, {
          headers: { Accept: "application/json", "User-Agent": "TW-Jin10-Edge/2.0" },
          signal: AbortSignal.timeout(6000),
        });
        if (!resp.ok) {
          await resp.body?.cancel();
          return;
        }
        const records = (await resp.json()) as unknown;
        if (!Array.isArray(records)) return;

        for (const rawRec of records) {
          if (!rawRec || typeof rawRec !== "object") continue;
          scanned += 1;

          // 清理官方 OpenAPI 偶發的欄位名尾端空白（如 "主旨 "）
          const rec: Record<string, unknown> = {};
          for (const [k, v] of Object.entries(rawRec as Record<string, unknown>)) {
            rec[k.trim()] = v;
          }

          const code = pickField(rec, ["公司代號", "SecuritiesCompanyCode", "CompanyCode", "Code"]);
          const name = pickField(rec, ["公司簡稱", "公司名稱", "CompanyName", "Name"]) || code;
          const subject = pickField(rec, ["主旨", "Subject", "Title"]);
          const desc = pickField(rec, ["說明", "Description", "Content"]) || subject;
          const rawDate = pickField(rec, ["發言日期", "DateOfSpokesman", "Date", "出表日期"]);
          const rawTime = pickField(rec, ["發言時間", "TimeOfSpokesman", "Time"]);
          const seq = pickField(rec, ["序號", "SeqNo", "Sequence"]);

          if (!code || !subject) continue;
          if (MOPS_BLACKLIST.some((bad) => subject.includes(bad))) continue;

          const isBlueChip = SHARED_BLUE_CHIP_CODES.has(code);
          const subjectLower = subject.toLowerCase();
          const hitHighImpact = MOPS_HIGH_IMPACT.some((kw) => subjectLower.includes(kw));
          if (!isBlueChip && !hitHighImpact) continue;

          const publishedAt = parseRocDateTimeIso(rawDate, rawTime, nowMs);
          const pubMs = Date.parse(publishedAt);
          if (!Number.isNaN(pubMs)) {
            const ageHours = (nowMs - pubMs) / 3600_000;
            if (ageHours < -2 || ageHours > 16) continue;
          }

          const marketLabel = market === "TWSE" ? "上市重訊" : "上櫃重訊";
          const sourceName = market === "TWSE" ? "證交所" : "櫃買中心";
          const title = `【${marketLabel}】${name} (${code}.TW) ${subject}`;
          const sourceUrl = `https://mops.twse.com.tw/mops/web/t05st01?co_id=${encodeURIComponent(code)}&date=${encodeURIComponent(rawDate)}&seq=${encodeURIComponent(seq)}&mkt=${market}`;
          const hashId = await makeHashId(sourceUrl, title);

          if (existingHashes.has(hashId)) continue;

          const meta = extractRuleBasedMetadata(`${title} ${desc}`, code);
          const tags = Array.from(new Set([code, "重訊", ...meta.themeTags])).slice(0, 6);
          const score = (isBlueChip ? 10 : 0) + (hitHighImpact ? 5 : 0);

          scored.push({
            score,
            publishedAt,
            row: {
              hash_id: hashId,
              published_at: publishedAt,
              title: enforceComplianceText(title.slice(0, 60)),
              content: enforceComplianceText(desc.slice(0, 140)),
              tw_impact: `${name} (${code}.TW) 發布官方${marketLabel}（快速通道即時上線，待 AI 補充產業鏈解讀）。`,
              importance: isBlueChip && hitHighImpact ? 4 : 3,
              sentiment: meta.sentiment,
              sentiment_score: meta.sentimentScore,
              tags,
              category: "mops",
              source_name: sourceName,
              source_url: sourceUrl,
              slug: null,
              ai_status: "pending_ai",
            },
          });
        }
      } catch {
        // 單端點失敗不中斷主流程
      }
    })
  );

  scored.sort((a, b) =>
    b.score !== a.score ? b.score - a.score : b.publishedAt.localeCompare(a.publishedAt)
  );

  return {
    rows: scored.slice(0, maxRows).map((s) => s.row),
    subrequests: endpoints.length,
    scanned,
  };
}
