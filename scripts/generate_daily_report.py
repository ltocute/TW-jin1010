#!/usr/bin/env python3
"""
台股版金十數據 (TW-Jin10) — 盤前早報 / 盤後覆盤自動生成腳本
使用方式：
  python scripts/generate_daily_report.py --type pre_market
  python scripts/generate_daily_report.py --type post_market

流程：
  1. 從 Supabase 撈取過去 16 小時內 importance >= 3 的 flash_news、最新 market_tickers 與當日重要 economic_events
  2. 呼叫 Gemini 2.5 Flash (Pydantic Structured Outputs) 生成高資訊密度 GEO 長文（含 3~5 點 30 秒重點摘要與 Markdown 數據表格）
  3. 嚴格遵守台灣《證券投資信託及顧問法》合規護欄，upsert 寫入 daily_reports
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from google.genai import types
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import (
    COMPLIANCE_SYSTEM_RULE,
    GEMINI_MODEL,
    configure_logging,
    enforce_compliance_text,
    get_gemini_client,
    get_supabase_client,
    now_tw,
    slugify_ascii,
)

logger = configure_logging("generate_daily_report")


class DailyReportOutput(BaseModel):
    title: str = Field(
        description="具 SEO 吸引力的繁體中文標題（包含「台股盤前早報」或「台股盤後覆盤」與當日核心焦點）"
    )
    slug: str = Field(
        description="簡短英文 SEO slug，格式 YYYY-MM-DD-pre-market-keyword 或 YYYY-MM-DD-post-market-keyword"
    )
    summary_bullets: list[str] = Field(
        min_length=3,
        max_length=5,
        description="3~5 點高資訊密度「30秒重點摘要」條列清單，適合讀者與 AI 搜尋引擎快速引用",
    )
    content_md: str = Field(
        description="完整繁體中文 Markdown 深度報告，必須包含至少 1 個標準 GFM 管線數據表格（| 欄位 | ... |）與標準化個股寫法如 台積電 (2330.TW)"
    )


def fetch_report_context(supabase) -> dict[str, Any]:
    current = now_tw()
    since_16h = (current - timedelta(hours=16)).isoformat(timespec="seconds")
    today_ymd = current.strftime("%Y-%m-%d")
    day_start = f"{today_ymd}T00:00:00+08:00"
    day_end = f"{today_ymd}T23:59:59+08:00"

    # 1. 過去 16 小時內 importance >= 3 的重點快訊
    news_res = (
        supabase.table("flash_news")
        .select(
            "published_at, title, content, tw_impact, importance, sentiment, tags, category"
        )
        .gte("importance", 3)
        .gte("published_at", since_16h)
        .order("published_at", desc=True)
        .limit(20)
        .execute()
    )
    news_rows = news_res.data or []

    # 若過去 16 小時無快訊（例如週末或剛建立資料庫測試時），降級取最新 10 則 importance >= 3 快訊
    if not news_rows:
        fallback_res = (
            supabase.table("flash_news")
            .select(
                "published_at, title, content, tw_impact, importance, sentiment, tags, category"
            )
            .gte("importance", 3)
            .order("published_at", desc=True)
            .limit(10)
            .execute()
        )
        news_rows = fallback_res.data or []

    # 2. 最新頂部連動指標
    tickers_res = (
        supabase.table("market_tickers")
        .select("symbol, name, price, change_pct, updated_at")
        .execute()
    )
    ticker_rows = tickers_res.data or []

    # 3. 當日重要財經日曆事件
    events_res = (
        supabase.table("economic_events")
        .select(
            "event_time, country, title, importance, previous_val, forecast_val, actual_val, impact_label, tw_note"
        )
        .gte("event_time", day_start)
        .lte("event_time", day_end)
        .order("event_time", desc=False)
        .execute()
    )
    event_rows = events_res.data or []

    return {
        "generated_at_tw": current.isoformat(timespec="seconds"),
        "today_ymd": today_ymd,
        "market_tickers": ticker_rows,
        "important_flash_news": news_rows,
        "today_economic_events": event_rows,
    }


def generate_report_with_gemini(
    report_type: str, context: dict[str, Any]
) -> DailyReportOutput:
    client = get_gemini_client()
    today_ymd = context["today_ymd"]
    type_label = "台股盤前早報" if report_type == "pre_market" else "台股盤後覆盤"

    system_prompt = f"""你是台灣專業財經媒體「台股戰情 TW-Jin10」的首席財經主編，負責撰寫高資訊密度、對搜尋引擎 (SEO) 與生成式 AI 搜尋 (GEO) 極度友善的《{type_label}》。

{COMPLIANCE_SYSTEM_RULE}

【撰寫結構與 GEO 規範】
1. `summary_bullets`：必須提供 3~5 點精煉的「30 秒重點摘要」，每點包含具體數據或實體代號。
2. `content_md`：
   - 使用標準 Markdown 二級標題（`##`）分段：例如「一、台美關鍵連動指標總覽」、「二、今日重點事件與族群焦點」、「三、後續總經日曆觀察清單」。
   - **必須包含至少 1 個標準 Markdown 管線表格**（`market_tickers` 數值對照表或焦點族群／事件整理表），數值漲跌幅請加上 `+` 或 `-` 符號（如 `+1.92%`、`-0.18%`）。
   - 提及台灣個股時統一使用「公司名稱 (4碼代號.TW)」格式，例如 `台積電 (2330.TW)`、`鴻海 (2317.TW)`。
   - 若輸入資料部分為空，請誠實依據現有資料客觀整理，切勿捏造未出現在輸入中的價格或財報數字。
3. `slug`：英文小寫連字號格式，以 `{today_ymd}-{report_type.replace('_', '-')}-` 開頭加上簡短英文關鍵字。
"""

    user_prompt = (
        f"請依據以下從 Supabase 撈取的最新台美市場資料，撰寫今日（{today_ymd}）的《{type_label}》：\n"
        + json.dumps(context, ensure_ascii=False)
    )

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=user_prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=DailyReportOutput,
            temperature=0.3,
        ),
    )

    return DailyReportOutput.model_validate_json(response.text)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="生成台股戰情盤前早報或盤後覆盤並寫入 Supabase daily_reports"
    )
    parser.add_argument(
        "--type",
        dest="report_type",
        required=True,
        choices=["pre_market", "post_market"],
        help="報告類型：pre_market（盤前早報）或 post_market（盤後覆盤）",
    )
    args = parser.parse_args()

    supabase = get_supabase_client()
    logger.info("正在從 Supabase 撈取 %s 所需之快訊、指標與日曆資料...", args.report_type)
    context = fetch_report_context(supabase)

    logger.info(
        "撈取完成：指標 %d 筆、重點快訊 %d 則、今日日曆 %d 筆。送交 %s 生成報告...",
        len(context["market_tickers"]),
        len(context["important_flash_news"]),
        len(context["today_economic_events"]),
        GEMINI_MODEL,
    )

    if (
        not context["market_tickers"]
        and not context["important_flash_news"]
        and not context["today_economic_events"]
    ):
        logger.warning(
            "資料庫目前完全無指標、快訊與日曆資料，請先執行 fetch_tickers.py / fetch_news.py / fetch_calendar.py。"
        )
        return 1

    report = generate_report_with_gemini(args.report_type, context)
    today_ymd = context["today_ymd"]
    slug = slugify_ascii(
        report.slug,
        date_prefix=today_ymd,
        fallback_suffix=args.report_type.replace("_", "-"),
    )

    clean_bullets = [
        enforce_compliance_text(str(b).strip()) or ""
        for b in report.summary_bullets[:5]
        if str(b).strip()
    ]

    row = {
        "slug": slug,
        "report_type": args.report_type,
        "title": enforce_compliance_text(report.title.strip()),
        "summary_bullets": clean_bullets,
        "content_md": enforce_compliance_text(report.content_md.strip()),
        "published_at": now_tw().isoformat(timespec="seconds"),
    }

    supabase.table("daily_reports").upsert(row, on_conflict="slug").execute()
    logger.info(
        "已成功寫入報告至 Supabase daily_reports！標題：%s | 路由：/reports/%s",
        row["title"],
        slug,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
