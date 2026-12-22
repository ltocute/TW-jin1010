/**
 * TW-jin1010 — Edge Gemini REST 批次改寫引擎（零外部 SDK，直呼 Google Generative Language REST）
 * 支援分層模型鏈降級、Structured Outputs (JSON Schema)、429／超時防呆與台灣法規合規護欄。
 */

import type { EnrichedCandidate } from "./dedup-scorer";

export const NEWS_MODEL_CHAIN = [
  "gemini-3.5-flash-lite",
  "gemini-3.1-flash-lite",
  "gemini-2.5-flash-lite",
] as const;

export interface GeminiRewrittenItem {
  index: number;
  skip: boolean;
  title: string;
  content: string;
  tw_impact: string;
  importance: number;
  sentiment: "bullish" | "bearish" | "neutral";
  sentiment_score: number;
  stock_codes: string[];
  theme_tags: string[];
  category: "us_market" | "tw_stock" | "macro" | "mops" | "industry";
  source_name?: string | null;
  slug?: string | null;
}

export interface GeminiBatchResult {
  items: GeminiRewrittenItem[];
  modelUsed: string;
  subrequests: number;
}

const COMPLIANCE_RULE = [
  "【台灣法規合規最高原則 — 絕對不可違反】",
  "1. 嚴禁出現任何投顧帶單、明示或暗示買賣建議字眼（如建議買進、建議賣出、目標價、抄底、必漲、穩賺、逢低布局、加碼、停損、獲利了結）。",
  "2. 僅能以客觀中立口吻描述事實數據、歷史連動關係、供應鏈關聯與市場關注焦點。",
  "3. 全文使用台灣繁體中文財經慣用語；提及台股公司時標準化為「公司名稱 (4碼代號.TW)」。",
].join("\n");

const BATCH_RESPONSE_SCHEMA = {
  type: "OBJECT",
  properties: {
    items: {
      type: "ARRAY",
      items: {
        type: "OBJECT",
        properties: {
          index: { type: "INTEGER" },
          skip: { type: "BOOLEAN" },
          title: { type: "STRING" },
          content: { type: "STRING" },
          tw_impact: { type: "STRING" },
          importance: { type: "INTEGER" },
          sentiment: { type: "STRING", enum: ["bullish", "bearish", "neutral"] },
          sentiment_score: { type: "NUMBER" },
          stock_codes: { type: "ARRAY", items: { type: "STRING" } },
          theme_tags: { type: "ARRAY", items: { type: "STRING" } },
          category: {
            type: "STRING",
            enum: ["us_market", "tw_stock", "macro", "mops", "industry"],
          },
          source_name: { type: "STRING", nullable: true },
          slug: { type: "STRING", nullable: true },
        },
        required: [
          "index",
          "skip",
          "title",
          "content",
          "tw_impact",
          "importance",
          "sentiment",
          "sentiment_score",
          "stock_codes",
          "theme_tags",
          "category",
        ],
      },
    },
  },
  required: ["items"],
};

function buildPrompts(
  candidates: EnrichedCandidate[],
  existingTitles: string[],
  todayYmd: string
): { systemInstruction: string; userPrompt: string } {
  const systemInstruction = `你是「台股戰情 TW-Jin10」即時新聞匯集主編，專責篩選台美政治與財金新聞中「會實質影響台股產業鏈」的情報。
${COMPLIANCE_RULE}
【過濾與去重】
1. 若與台股產業鏈（半導體、AI伺服器、電子代工、記憶體、蘋概、航運、重電能源、軍工、生技、金融、營建、關稅貿易、匯率美債、台海地緣政治）無明顯實質影響，設為 "skip": true。
2. 若與 existing_titles 或同批次前面條目為同一事件且無新數據，設為 "skip": true。
【輸出規則】
1. title <= 35字；content 為 1~3 句客觀高密度繁中快訊，嚴禁全文照抄。
2. importance 1~5（重大總經／關稅制裁／權值劇烈波動／台積電重大消息才給 4~5）；僅 skip=false 且 importance>=4 產出英文 slug（${todayYmd}-short-keyword），其餘 null。
3. stock_codes 填相關台股4碼或美股代號；theme_tags 填 2~4 個題材標籤；sentiment_score 介於 -1.0 至 1.0。`;

  const payload = {
    existing_titles: existingTitles.slice(0, 35),
    candidates: candidates.map((c, idx) => ({
      index: idx,
      layer: c.layer,
      src: c.sourceName,
      cat: c.hintCategory,
      code: c.stockCode ?? null,
      buzz: c.resonanceCount,
      title: c.title.slice(0, 80),
      summary: c.summary.slice(0, 120),
    })),
  };

  return {
    systemInstruction,
    userPrompt: `請去重並批次改寫以下 ${candidates.length} 則候選新聞：\n${JSON.stringify(payload)}`,
  };
}

function parseGeminiResponseText(rawJson: string): GeminiRewrittenItem[] | null {
  try {
    const parsed = JSON.parse(rawJson) as { items?: unknown };
    if (!parsed || !Array.isArray(parsed.items)) return null;
    const valid: GeminiRewrittenItem[] = [];
    for (const entry of parsed.items) {
      if (!entry || typeof entry !== "object") continue;
      const e = entry as Record<string, unknown>;
      const sentiment =
        e.sentiment === "bullish" || e.sentiment === "bearish" ? e.sentiment : "neutral";
      const cat =
        e.category === "us_market" ||
        e.category === "tw_stock" ||
        e.category === "macro" ||
        e.category === "mops" ||
        e.category === "industry"
          ? e.category
          : "tw_stock";
      const scoreNum = Number(e.sentiment_score ?? 0);
      valid.push({
        index: Number(e.index ?? -1),
        skip: Boolean(e.skip),
        title: String(e.title ?? "").trim(),
        content: String(e.content ?? "").trim(),
        tw_impact: String(e.tw_impact ?? "").trim(),
        importance: Math.max(1, Math.min(5, Math.round(Number(e.importance ?? 2)))),
        sentiment,
        sentiment_score: Number.isFinite(scoreNum)
          ? Math.max(-1, Math.min(1, Math.round(scoreNum * 100) / 100))
          : 0,
        stock_codes: Array.isArray(e.stock_codes)
          ? e.stock_codes.map((x) => String(x).trim()).filter(Boolean)
          : [],
        theme_tags: Array.isArray(e.theme_tags)
          ? e.theme_tags.map((x) => String(x).trim()).filter(Boolean)
          : [],
        category: cat,
        source_name: typeof e.source_name === "string" ? e.source_name : null,
        slug: typeof e.slug === "string" ? e.slug : null,
      });
    }
    return valid;
  } catch {
    return null;
  }
}

export async function rewriteBatchWithGeminiRest(
  apiKey: string,
  candidates: EnrichedCandidate[],
  existingTitles: string[],
  todayYmd: string,
  options?: { timeoutMs?: number; modelChain?: readonly string[] }
): Promise<GeminiBatchResult | null> {
  if (!apiKey || candidates.length === 0) return null;

  const chain = options?.modelChain ?? NEWS_MODEL_CHAIN;
  const timeoutMs = options?.timeoutMs ?? 12_000;
  const { systemInstruction, userPrompt } = buildPrompts(candidates, existingTitles, todayYmd);

  const requestBody = JSON.stringify({
    systemInstruction: { parts: [{ text: systemInstruction }] },
    contents: [{ role: "user", parts: [{ text: userPrompt }] }],
    generationConfig: {
      temperature: 0.2,
      responseMimeType: "application/json",
      responseSchema: BATCH_RESPONSE_SCHEMA,
    },
  });

  let subrequests = 0;

  for (const model of chain) {
    subrequests += 1;
    const url = `https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent`;
    try {
      const resp = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-goog-api-key": apiKey,
        },
        body: requestBody,
        signal: AbortSignal.timeout(timeoutMs),
      });

      if (resp.status === 429 || resp.status === 503 || resp.status === 504) {
        const snippet = (await resp.text()).slice(0, 200);
        console.warn(
          JSON.stringify({
            level: "warn",
            event: "gemini_edge_failover",
            model,
            status: resp.status,
            detail: snippet,
          })
        );
        continue;
      }

      if (!resp.ok) {
        const snippet = (await resp.text()).slice(0, 200);
        console.warn(
          JSON.stringify({
            level: "warn",
            event: "gemini_edge_http_error",
            model,
            status: resp.status,
            detail: snippet,
          })
        );
        continue;
      }

      const data = (await resp.json()) as {
        candidates?: { content?: { parts?: { text?: string }[] } }[];
      };
      const rawText = data?.candidates?.[0]?.content?.parts?.[0]?.text ?? "";
      const items = parseGeminiResponseText(rawText);
      if (items !== null) {
        return { items, modelUsed: model, subrequests };
      }
    } catch (err) {
      console.warn(
        JSON.stringify({
          level: "warn",
          event: "gemini_edge_exception",
          model,
          error: err instanceof Error ? `${err.name}: ${err.message}` : String(err),
        })
      );
    }
  }

  return null;
}
