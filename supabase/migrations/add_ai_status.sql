-- ============================================================================
-- TW-jin1010 (台股戰情 TW-Jin10) — AI 處理狀態與情緒分數欄位 Migration
-- 特性：可重複執行 (IF NOT EXISTS)、相容既有資料與 RLS 政策
--
-- 用途：
-- 1. 支援 Gemini 429 / 超時降級時標記 ai_status = 'pending_ai'，後續由輕量補跑函式回填。
-- 2. 新增數值型 sentiment_score (-1.00 ~ 1.00)，搭配既有 sentiment ('bullish'|'bearish'|'neutral')。
-- 3. 新增 created_at (寫入時間) 供盤中失聯告警 (Dead-Man's Switch) 精準監測寫入延遲。
-- ============================================================================

ALTER TABLE public.flash_news
    ADD COLUMN IF NOT EXISTS ai_status text NOT NULL DEFAULT 'completed';

-- 以 DO 區塊確保 CHECK 約束可重複執行不報錯
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'flash_news_ai_status_check'
          AND conrelid = 'public.flash_news'::regclass
    ) THEN
        ALTER TABLE public.flash_news
            ADD CONSTRAINT flash_news_ai_status_check
            CHECK (ai_status IN ('completed', 'pending_ai', 'failed'));
    END IF;
END;
$$;

ALTER TABLE public.flash_news
    ADD COLUMN IF NOT EXISTS sentiment_score numeric(4,2);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'flash_news_sentiment_score_check'
          AND conrelid = 'public.flash_news'::regclass
    ) THEN
        ALTER TABLE public.flash_news
            ADD CONSTRAINT flash_news_sentiment_score_check
            CHECK (sentiment_score BETWEEN -1.00 AND 1.00);
    END IF;
END;
$$;

ALTER TABLE public.flash_news
    ADD COLUMN IF NOT EXISTS created_at timestamptz DEFAULT now();

-- 部分索引：僅收錄 pending_ai 列，補跑查詢體積小、速度極快
CREATE INDEX IF NOT EXISTS idx_flash_news_pending_ai
    ON public.flash_news (published_at ASC)
    WHERE ai_status = 'pending_ai';

-- 寫入時間倒序索引：供 Dead-Man's Switch 快速查詢最新入庫時間
CREATE INDEX IF NOT EXISTS idx_flash_news_created_at
    ON public.flash_news (created_at DESC);

ANALYZE public.flash_news;
