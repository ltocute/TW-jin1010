# AGENTS.md - 台股版金十數據 (TW-Jin10) 專案開發規格書

## 1. 專案願景與核心定位
打造一個專注於「台股與美股高度連動」的極速財經快訊與財經日曆網站（對標金十數據 Jin10）。
- **核心價值**：極速資訊流、重要快訊標紅、台股連動白話解讀、台美財經日曆（前值／預期／公佈值對比）、極致 SEO/GEO 搜尋收錄，以及合規且不干擾閱讀的廣告變現。
- **目標受眾**：台灣股市投資人、關注美股夜盤與總經數據的當沖／波段交易者。

---

## 2. 技術棧與零成本限制 (Strict Free-Tier Stack)
本專案嚴格遵守「零元免費額度（$0/月）」架構，開發時須注意各平台限制：

- **前端框架**：Next.js 15+ (App Router, TypeScript), Tailwind CSS, Lucide Icons
- **資料庫**：Supabase (PostgreSQL Free Tier, 500MB)
- **託管平台**：Vercel (Hobby Free Tier)
  - ⚠️ **嚴禁**在 Vercel Serverless Function 執行長時間爬蟲（避免觸發 10 秒 Timeout）。
- **自動化管線**：Python 3.11+ 腳本存放於 `/scripts`，由 **GitHub Actions** 定時排程執行並寫入 Supabase。
- **AI 改寫引擎**：Google Gemini API (`gemini-2.5-flash` 免費層級)，一律使用 Structured Outputs (JSON) 並採用批次處理（Batch Prompt）以節省呼叫次數。
- **渲染策略**：首頁、快訊頁、財經日曆頁與報告頁必須使用 **SSR 或 ISR (`revalidate = 60`)**，確保 Google 與 AI 搜尋爬蟲直接讀取完整 HTML，不可僅靠 Client-side Loading 渲染主要內容。

---

## 3. 資料庫結構設計 (Supabase PostgreSQL)
請於 `supabase/schema.sql` 維護以下 4 張核心資料表。所有資料表皆須開啟 **RLS (Row Level Security)**：允許匿名公開 `SELECT`，僅 `service_role` 可執行 `INSERT` / `UPDATE` / `DELETE`。

### 3.1 `flash_news` (即時市場快訊)
- `id` (`uuid`, PK, default `gen_random_uuid()`)
- `hash_id` (`text`, UNIQUE, NOT NULL — 用於爬蟲去重)
- `published_at` (`timestamptz`, NOT NULL, 建立 DESC 索引)
- `title` (`text`, NOT NULL — 精簡標題)
- `content` (`text`, NOT NULL — 1~3 句金十風格快訊本體)
- `tw_impact` (`text` — 一句話台股連動白話解讀)
- `importance` (`int`, default `2`, range `1..5` — `>=4` 前端強制標紅加粗)
- `sentiment` (`text` — `'bullish' | 'bearish' | 'neutral'`)
- `tags` (`text[]` — 連動標籤，如 `['2330', '費半', 'AI伺服器']`)
- `category` (`text` — `'us_market' | 'tw_stock' | 'macro' | 'mops' | 'industry'`)
- `source_name` (`text`)
- `source_url` (`text`)
- `slug` (`text`, UNIQUE — 4 星以上重要快訊產生獨立 SEO 網址用)

### 3.2 `economic_events` (台美財經日曆)
- `id` (`uuid`, PK, default `gen_random_uuid()`)
- `event_key` (`text`, UNIQUE, NOT NULL — 用於更新同一事件的公佈值)
- `event_time` (`timestamptz`, NOT NULL, 建立索引)
- `country` (`text`, NOT NULL — `'US' | 'TW' | 'JP' | 'CN'`)
- `title` (`text`, NOT NULL — 繁體中文事件名稱，如「美國 12 月 CPI 年增率」)
- `importance` (`int`, default `2`, range `1..3` — 3 顆星為最高重點)
- `previous_val` (`text` — 前值)
- `forecast_val` (`text` — 預期值)
- `actual_val` (`text` — 公佈值，未公佈為 `null`)
- `impact_label` (`text` — `'bullish_tw' | 'bearish_tw' | 'neutral' | 'pending'`)
- `tw_note` (`text` — 簡短說明此數據對台股資金與電子股的意義)

### 3.3 `market_tickers` (頂部即時連動指標)
- `symbol` (`text`, PK — 如 `^TWII`, `TSM`, `^SOX`, `NVDA`, `^VIX`, `TWD=X`)
- `name` (`text`, NOT NULL — 中文顯示名稱)
- `price` (`numeric`)
- `change_pct` (`numeric`)
- `updated_at` (`timestamptz`, default `now()`)

### 3.4 `daily_reports` (盤前早報 / 盤後覆盤 — SEO & GEO 核心長文)
- `id` (`uuid`, PK, default `gen_random_uuid()`)
- `slug` (`text`, UNIQUE, NOT NULL)
- `report_type` (`text`, NOT NULL — `'pre_market' | 'post_market'`)
- `title` (`text`, NOT NULL)
- `summary_bullets` (`jsonb` — 30 秒重點摘要陣列)
- `content_md` (`text`, NOT NULL — 含 HTML/Markdown 數據表格的深度整理)
- `published_at` (`timestamptz`, NOT NULL)

---

## 4. UI/UX 與金十風格設計規範
- **色彩系統**：專業財經終端機質感（乾淨白底 `#FFFFFF` / 淺灰區塊 `#F8FAFC` + 深灰文字 `#0F172A`）。嚴格採用台股慣用色彩：**紅漲 (`#DC2626`) 綠跌 (`#16A34A`)**。
- **快訊分級呈現**：
  - 1~3 星：標準深灰字體。
  - 4~5 星（重要快訊）：醒目紅色字體 + 加粗 + 左側紅色強調條，讓使用者掃一眼就能抓住重點。
- **首頁版面配置（Desktop 2:1 雙欄 / Mobile 單欄）**：
  - **Top Ticker Bar**：置頂顯示美台連動關鍵指標（加權指數、台積電 ADR、費城半導體、輝達 NVDA、美元兌台幣、VIX 恐慌指數），顯示最新價與漲跌幅。
  - **主欄（左側）**：
    - 快速篩選工具列：分類 Tab（全部 / 美股連動 / 台股重訊 / 總經 / 產業）、「只看重要標紅」Toggle 開關、關鍵字／個股代號搜尋框。
    - 即時快訊時間軸：左側顯示台灣時間 `HH:mm`，右側顯示快訊內容、台股影響提示框（可辨識偏多/偏空/中性）、可點擊的標籤 Chip。
  - **側邊欄（右側）**：
    - **今日重要財經日曆卡片**：顯示下一場即將公佈的重點事件倒數計時，以及今日已公佈數據（前值/預期/公佈），底部附「查看完整財經日曆」連結至 `/calendar`。
    - **熱門連動標籤**：點擊可快速篩選。
    - **Sticky 廣告容器**：`300x250` 或 `300x600`，隨捲動固定。

### 4.1 財經日曆模組 (`/calendar`)
- 支援**日期切換**（昨日 / 今日 / 明日 / 本週）、**地區篩選**（全部 / 美國 / 台灣）、**重要度篩選**（只看 3 星重點）。
- 表格清晰呈現：台灣時間 (`UTC+8`)、國別標示、星等、事件名稱、前值、預期值、公佈值、對台股影響徽章（利多/利空/符合預期/待公佈）。
- 針對距離公佈 24 小時內的 3 星事件顯示即時倒數計時。

---

## 5. SEO、GEO 與廣告變現強制規範

### 5.1 SEO (搜尋引擎最佳化)
- 實作動態 `src/app/sitemap.ts`（涵蓋首頁、日曆、所有重點快訊、盤前/盤後報告、熱門個股頁）與 `src/app/robots.ts`。
- 獨立路由規劃：
  - `/news/[slug]`：4 星以上重點快訊獨立頁
  - `/calendar`：台美財經日曆專頁
  - `/reports/[slug]`：每日盤前早報／盤後覆盤頁
  - `/stock/[code]`：個股連動快訊聚合頁（如 `/stock/2330`）
- 埋設 **JSON-LD 結構化資料**：
  - 首頁：`LiveBlogPosting`
  - 快訊頁與報告頁：`NewsArticle`
  - 財經日曆重點事件：`Event`

### 5.2 GEO (生成式引擎最佳化)
- 在 `public/llms.txt` 清楚描述網站定位、台美連動數據範圍、更新頻率與核心路由，方便 AI 爬蟲索引。
- **實體標準化**：提及台股個股時，盡量統一標註完整名稱與代號（如 `台積電 (2330.TW)`）。
- **高資訊密度摘要**：每篇盤前/盤後報告開頭必須包含 `<section aria-label="30秒重點摘要">` 條列清單與標準 HTML `<table>` 數據表，提高被 ChatGPT / Perplexity / Gemini 引用的機率。

### 5.3 廣告預留位 (AdSense Ready & Zero CLS)
- 建立統一的 `<AdSlot slotId="..." format="in-feed | sidebar | anchor" />` 元件。
- **零版面跳動 (Zero CLS)**：所有廣告容器必須設定固定的 `min-height`（例如原生廣告 `min-h-[120px]`、側欄 `min-h-[250px]`），未接正式 AdSense 前顯示乾淨的低調佔位框（開發環境可見）。
- **版位配置**：
  1. 快訊流中每 **8 則**快訊插入 1 個原生廣告位（In-Feed）。
  2. 桌機右側欄配置 1 個 Sticky 廣告位。
  3. 手機版底部預留可關閉的錨定廣告位（Anchor Ad）。

---

## 6. 台灣法規合規護欄 (Mandatory)
為符合台灣《證券投資信託及顧問法》規範，全站與 AI 產線必須遵守：
1. **免責聲明**：全站 Footer 與每則 AI「台股影響」區塊下方，必須明確標示：「本站資訊與 AI 連動分析僅供客觀數據整理與市場參考，不構成任何投資建議或買賣依據，投資人應獨立判斷並自負風險。」
2. **Prompt 絕對禁令**：所有傳給 Gemini 的 System Prompt **嚴禁**出現「建議買進」、「建議賣出」、「目標價」、「抄底」、「必漲」、「穩賺」等投顧帶單字眼；僅能客觀描述「歷史連動關係」、「市場資金關注焦點」與「數據高於／低於預期」。

---

## 7. 開發、測試與安全規則
- **響應式驗證**：任何新增頁面或元件皆須同時相容 Desktop (`1280px`) 與 Mobile (`390px`)。
- **建置檢查**：每次完成一個階段或修改程式碼後，必須執行 `npm run build` 確認無 TypeScript 或 Next.js 建置錯誤。
- **機密管理**：嚴禁將任何 API Key 或 `SUPABASE_SERVICE_ROLE_KEY` 寫死在程式碼中，一律透過 `.env.local` 與 GitHub Secrets 讀取。