# 自動化資料管線 (`scripts/`)

本目錄存放台股版金十數據 (TW-Jin10) 的 Python 3.11+ 資料抓取與 Gemini 2.5 Flash 批次改寫管線（供本機執行或 GitHub Actions 定時排程，嚴禁部署於 Vercel Serverless Function）。

## 環境準備

1. 確認已於專案根目錄 `.env.local`（或系統環境變數 / GitHub Secrets）設定：
   ```env
   NEXT_PUBLIC_SUPABASE_URL=https://<your-project>.supabase.co
   NEXT_PUBLIC_SUPABASE_ANON_KEY=<your-anon-key>
   SUPABASE_SERVICE_ROLE_KEY=<your-service-role-key>
   GEMINI_API_KEY=<your-gemini-api-key>
   ```
2. 安裝 Python 套件：
   ```bash
   pip install -r scripts/requirements.txt
   ```

## 核心腳本一覽與執行順序

```bash
# 1. 抓取 6 項台美連動即時指標 -> market_tickers
python scripts/fetch_tickers.py

# 2. 抓取國際財經 RSS + TWSE OpenAPI 重訊，去重後批次呼叫 Gemini 改寫 -> flash_news
python scripts/fetch_news.py

# 3. 抓取 ForexFactory 美國重點財經日曆，僅針對新事件/新公佈值呼叫 Gemini -> economic_events
python scripts/fetch_calendar.py

# 4. 生成盤前早報或盤後覆盤長文（含 30 秒摘要與 Markdown 表格）-> daily_reports
python scripts/generate_daily_report.py --type pre_market
python scripts/generate_daily_report.py --type post_market
```

## 測試資料初始化（不需 Gemini Key）

```bash
python scripts/seed_supabase.py
```
