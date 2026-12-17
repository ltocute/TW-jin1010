-- ============================================================================
-- 台股版金十數據 (TW-Jin10) - Supabase PostgreSQL 核心資料庫結構
-- 依據 AGENTS.md 規格建立 4 張核心資料表與 RLS 安全政策
-- ============================================================================

-- 啟用 pgcrypto 擴充功能以支援 gen_random_uuid()
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ============================================================================
-- 3.1 flash_news (即時市場快訊)
-- ============================================================================
CREATE TABLE IF NOT EXISTS public.flash_news (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hash_id      text UNIQUE NOT NULL,
    published_at timestamptz NOT NULL,
    title        text NOT NULL,
    content      text NOT NULL,
    tw_impact    text,
    importance   int NOT NULL DEFAULT 2 CHECK (importance BETWEEN 1 AND 5),
    sentiment    text CHECK (sentiment IN ('bullish', 'bearish', 'neutral')),
    tags         text[] NOT NULL DEFAULT '{}',
    category     text CHECK (category IN ('us_market', 'tw_stock', 'macro', 'mops', 'industry')),
    source_name  text,
    source_url   text,
    slug         text UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_flash_news_published_at
    ON public.flash_news (published_at DESC);

CREATE INDEX IF NOT EXISTS idx_flash_news_category
    ON public.flash_news (category);

CREATE INDEX IF NOT EXISTS idx_flash_news_importance
    ON public.flash_news (importance);

CREATE INDEX IF NOT EXISTS idx_flash_news_tags
    ON public.flash_news USING GIN (tags);

-- ============================================================================
-- 3.2 economic_events (台美財經日曆)
-- ============================================================================
CREATE TABLE IF NOT EXISTS public.economic_events (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_key    text UNIQUE NOT NULL,
    event_time   timestamptz NOT NULL,
    country      text NOT NULL CHECK (country IN ('US', 'TW', 'JP', 'CN')),
    title        text NOT NULL,
    importance   int NOT NULL DEFAULT 2 CHECK (importance BETWEEN 1 AND 3),
    previous_val text,
    forecast_val text,
    actual_val   text,
    impact_label text NOT NULL DEFAULT 'pending' CHECK (impact_label IN ('bullish_tw', 'bearish_tw', 'neutral', 'pending')),
    tw_note      text
);

CREATE INDEX IF NOT EXISTS idx_economic_events_event_time
    ON public.economic_events (event_time ASC);

CREATE INDEX IF NOT EXISTS idx_economic_events_country
    ON public.economic_events (country);

-- ============================================================================
-- 3.3 market_tickers (頂部即時連動指標)
-- ============================================================================
CREATE TABLE IF NOT EXISTS public.market_tickers (
    symbol     text PRIMARY KEY,
    name       text NOT NULL,
    price      numeric,
    change_pct numeric,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- ============================================================================
-- 3.4 daily_reports (盤前早報 / 盤後覆盤 — SEO & GEO 核心長文)
-- ============================================================================
CREATE TABLE IF NOT EXISTS public.daily_reports (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug            text UNIQUE NOT NULL,
    report_type     text NOT NULL CHECK (report_type IN ('pre_market', 'post_market')),
    title           text NOT NULL,
    summary_bullets jsonb NOT NULL DEFAULT '[]'::jsonb,
    content_md      text NOT NULL,
    published_at    timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_daily_reports_published_at
    ON public.daily_reports (published_at DESC);

-- ============================================================================
-- Row Level Security (RLS) 安全政策
-- 所有資料表皆開啟 RLS：允許匿名公開 SELECT，僅 service_role 可 INSERT / UPDATE / DELETE
-- ============================================================================
ALTER TABLE public.flash_news ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.economic_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.market_tickers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.daily_reports ENABLE ROW LEVEL SECURITY;

-- 匿名與一般連線公開唯讀 (SELECT)
DROP POLICY IF EXISTS "Allow public read on flash_news" ON public.flash_news;
CREATE POLICY "Allow public read on flash_news"
    ON public.flash_news
    FOR SELECT
    TO anon, authenticated
    USING (true);

DROP POLICY IF EXISTS "Allow public read on economic_events" ON public.economic_events;
CREATE POLICY "Allow public read on economic_events"
    ON public.economic_events
    FOR SELECT
    TO anon, authenticated
    USING (true);

DROP POLICY IF EXISTS "Allow public read on market_tickers" ON public.market_tickers;
CREATE POLICY "Allow public read on market_tickers"
    ON public.market_tickers
    FOR SELECT
    TO anon, authenticated
    USING (true);

DROP POLICY IF EXISTS "Allow public read on daily_reports" ON public.daily_reports;
CREATE POLICY "Allow public read on daily_reports"
    ON public.daily_reports
    FOR SELECT
    TO anon, authenticated
    USING (true);

-- 僅允許 service_role 執行寫入、更新與刪除 (INSERT / UPDATE / DELETE)
DROP POLICY IF EXISTS "Allow service_role write on flash_news" ON public.flash_news;
CREATE POLICY "Allow service_role write on flash_news"
    ON public.flash_news
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS "Allow service_role write on economic_events" ON public.economic_events;
CREATE POLICY "Allow service_role write on economic_events"
    ON public.economic_events
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS "Allow service_role write on market_tickers" ON public.market_tickers;
CREATE POLICY "Allow service_role write on market_tickers"
    ON public.market_tickers
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS "Allow service_role write on daily_reports" ON public.daily_reports;
CREATE POLICY "Allow service_role write on daily_reports"
    ON public.daily_reports
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);
