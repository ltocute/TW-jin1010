export type FlashNewsSentiment = "bullish" | "bearish" | "neutral";

export type FlashNewsCategory =
  | "us_market"
  | "tw_stock"
  | "macro"
  | "mops"
  | "industry";

export interface FlashNews {
  id: string;
  hash_id: string;
  published_at: string;
  title: string;
  content: string;
  tw_impact: string | null;
  importance: number; // 1..5 (>=4 前端強制標紅加粗)
  sentiment: FlashNewsSentiment | null;
  tags: string[];
  category: FlashNewsCategory | null;
  source_name: string | null;
  source_url: string | null;
  slug: string | null;
}

export type EventCountry = "US" | "TW" | "JP" | "CN";

export type EventImpactLabel =
  | "bullish_tw"
  | "bearish_tw"
  | "neutral"
  | "pending";

export interface EconomicEvent {
  id: string;
  event_key: string;
  event_time: string;
  country: EventCountry;
  title: string;
  importance: number; // 1..3 (3 顆星為最高重點)
  previous_val: string | null;
  forecast_val: string | null;
  actual_val: string | null;
  impact_label: EventImpactLabel;
  tw_note: string | null;
}

export interface MarketTicker {
  symbol: string;
  name: string;
  price: number;
  change_pct: number;
  updated_at: string;
}

export type DailyReportType = "pre_market" | "post_market";

export interface DailyReport {
  id: string;
  slug: string;
  report_type: DailyReportType;
  title: string;
  summary_bullets: string[];
  content_md: string;
  published_at: string;
}
