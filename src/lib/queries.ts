import {
  getCurrentTaiwanDateKey,
} from "@/lib/formatters";
import { createServerSupabaseClient } from "@/lib/supabase";
import type {
  DailyReport,
  EconomicEvent,
  EventCountry,
  FlashNews,
  FlashNewsCategory,
  MarketTicker,
} from "@/types/database";

// 頂部連動指標預設排序（依 AGENTS.md 規格優先呈現台美核心指標）
const TICKER_DISPLAY_ORDER = ["^TWII", "TSM", "^SOX", "NVDA", "TWD=X", "^VIX"];

export interface GetFlashNewsOptions {
  limit?: number;
  category?: FlashNewsCategory;
  minImportance?: number;
  tag?: string;
  query?: string;
}

export type EconomicDateRange =
  | "yesterday"
  | "today"
  | "tomorrow"
  | "week"
  | "all";

export interface GetEconomicEventsOptions {
  dateRange?: EconomicDateRange;
  country?: EventCountry;
  minImportance?: number;
}

function getTaiwanDayRangeIso(offsetDays: number): {
  startIso: string;
  endIso: string;
} {
  const dateKey = getCurrentTaiwanDateKey(offsetDays);
  return {
    startIso: `${dateKey}T00:00:00+08:00`,
    endIso: `${dateKey}T23:59:59+08:00`,
  };
}

function getCurrentTaiwanWeekRangeIso(): { startIso: string; endIso: string } {
  const nowTw = new Date(Date.now() + 8 * 60 * 60 * 1000);
  const dayOfWeek = nowTw.getUTCDay(); // 0=日, 1=一 ... 6=六
  const diffToMonday = dayOfWeek === 0 ? -6 : 1 - dayOfWeek;

  const startKey = getCurrentTaiwanDateKey(diffToMonday);
  const endKey = getCurrentTaiwanDateKey(diffToMonday + 6);

  return {
    startIso: `${startKey}T00:00:00+08:00`,
    endIso: `${endKey}T23:59:59+08:00`,
  };
}

function sanitizePostgrestFilterValue(input: string): string {
  // 移除可能干擾 PostgREST or(...) 語法的保留字元
  return input.replace(/[(),.%]/g, " ").trim();
}

/**
 * 讀取頂部即時連動指標 (market_tickers)
 */
export async function getMarketTickers(): Promise<MarketTicker[]> {
  const supabase = createServerSupabaseClient();
  if (!supabase) return [];

  try {
    const { data, error } = await supabase
      .from("market_tickers")
      .select("symbol, name, price, change_pct, updated_at");

    if (error || !data) {
      return [];
    }

    const normalized: MarketTicker[] = data.map((row) => ({
      symbol: String(row.symbol),
      name: String(row.name),
      price: Number(row.price ?? 0),
      change_pct: Number(row.change_pct ?? 0),
      updated_at: String(row.updated_at),
    }));

    return normalized.sort((a, b) => {
      const idxA = TICKER_DISPLAY_ORDER.indexOf(a.symbol);
      const idxB = TICKER_DISPLAY_ORDER.indexOf(b.symbol);
      const orderA = idxA === -1 ? 999 : idxA;
      const orderB = idxB === -1 ? 999 : idxB;
      return orderA - orderB;
    });
  } catch {
    return [];
  }
}

/**
 * 讀取即時市場快訊 (flash_news)，依 published_at 降冪排序
 */
export async function getFlashNews(
  options: GetFlashNewsOptions = {}
): Promise<FlashNews[]> {
  const supabase = createServerSupabaseClient();
  if (!supabase) return [];

  const { limit = 50, category, minImportance, tag, query } = options;

  try {
    let builder = supabase
      .from("flash_news")
      .select(
        "id, hash_id, published_at, title, content, tw_impact, importance, sentiment, tags, category, source_name, source_url, slug"
      )
      .order("published_at", { ascending: false })
      .limit(limit);

    if (category) {
      builder = builder.eq("category", category);
    }

    if (typeof minImportance === "number" && minImportance > 0) {
      builder = builder.gte("importance", minImportance);
    }

    if (tag && tag.trim().length > 0) {
      builder = builder.contains("tags", [tag.trim()]);
    }

    if (query && query.trim().length > 0) {
      const safe = sanitizePostgrestFilterValue(query);
      if (safe.length > 0) {
        builder = builder.or(
          `title.ilike.%${safe}%,content.ilike.%${safe}%,tw_impact.ilike.%${safe}%`
        );
      }
    }

    const { data, error } = await builder;
    if (error || !data) {
      return [];
    }

    return data.map((row) => ({
      ...row,
      tags: Array.isArray(row.tags) ? row.tags : [],
    })) as FlashNews[];
  } catch {
    return [];
  }
}

/**
 * 依 slug 讀取單篇重點快訊 (flash_news)
 */
export async function getFlashNewsBySlug(
  slug: string
): Promise<FlashNews | null> {
  const supabase = createServerSupabaseClient();
  if (!supabase || !slug) return null;

  try {
    const { data, error } = await supabase
      .from("flash_news")
      .select(
        "id, hash_id, published_at, title, content, tw_impact, importance, sentiment, tags, category, source_name, source_url, slug"
      )
      .eq("slug", slug)
      .maybeSingle();

    if (error || !data) {
      return null;
    }

    return {
      ...data,
      tags: Array.isArray(data.tags) ? data.tags : [],
    } as FlashNews;
  } catch {
    return null;
  }
}

/**
 * 讀取台美財經日曆事件 (economic_events)，依 event_time 升冪排序
 */
export async function getEconomicEvents(
  options: GetEconomicEventsOptions = {}
): Promise<EconomicEvent[]> {
  const supabase = createServerSupabaseClient();
  if (!supabase) return [];

  const { dateRange = "all", country, minImportance } = options;

  try {
    let builder = supabase
      .from("economic_events")
      .select(
        "id, event_key, event_time, country, title, importance, previous_val, forecast_val, actual_val, impact_label, tw_note"
      )
      .order("event_time", { ascending: true });

    if (dateRange === "yesterday") {
      const { startIso, endIso } = getTaiwanDayRangeIso(-1);
      builder = builder.gte("event_time", startIso).lte("event_time", endIso);
    } else if (dateRange === "today") {
      const { startIso, endIso } = getTaiwanDayRangeIso(0);
      builder = builder.gte("event_time", startIso).lte("event_time", endIso);
    } else if (dateRange === "tomorrow") {
      const { startIso, endIso } = getTaiwanDayRangeIso(1);
      builder = builder.gte("event_time", startIso).lte("event_time", endIso);
    } else if (dateRange === "week") {
      const { startIso, endIso } = getCurrentTaiwanWeekRangeIso();
      builder = builder.gte("event_time", startIso).lte("event_time", endIso);
    }

    if (country) {
      builder = builder.eq("country", country);
    }

    if (typeof minImportance === "number" && minImportance > 0) {
      builder = builder.gte("importance", minImportance);
    }

    const { data, error } = await builder;
    if (error || !data) {
      return [];
    }

    return data as EconomicEvent[];
  } catch {
    return [];
  }
}

/**
 * 讀取盤前早報／盤後覆盤列表 (daily_reports)，依 published_at 降冪排序
 */
export async function getDailyReports(limit = 10): Promise<DailyReport[]> {
  const supabase = createServerSupabaseClient();
  if (!supabase) return [];

  try {
    const { data, error } = await supabase
      .from("daily_reports")
      .select(
        "id, slug, report_type, title, summary_bullets, content_md, published_at"
      )
      .order("published_at", { ascending: false })
      .limit(limit);

    if (error || !data) {
      return [];
    }

    return data.map((row) => ({
      ...row,
      summary_bullets: Array.isArray(row.summary_bullets)
        ? row.summary_bullets.map(String)
        : [],
    })) as DailyReport[];
  } catch {
    return [];
  }
}

/**
 * 依 slug 讀取單篇盤前早報／盤後覆盤 (daily_reports)
 */
export async function getDailyReportBySlug(
  slug: string
): Promise<DailyReport | null> {
  const supabase = createServerSupabaseClient();
  if (!supabase || !slug) return null;

  try {
    const { data, error } = await supabase
      .from("daily_reports")
      .select(
        "id, slug, report_type, title, summary_bullets, content_md, published_at"
      )
      .eq("slug", slug)
      .maybeSingle();

    if (error || !data) {
      return null;
    }

    return {
      ...data,
      summary_bullets: Array.isArray(data.summary_bullets)
        ? data.summary_bullets.map(String)
        : [],
    } as DailyReport;
  } catch {
    return null;
  }
}
