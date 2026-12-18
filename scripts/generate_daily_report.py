#!/usr/bin/env python3
"""
台股版金十數據 (TW-Jin10) — 每 6 小時台美政治財金綜合報告自動生成腳本
使用方式：
  python scripts/generate_daily_report.py                      # 預設產生 6 小時綜合報告 (comprehensive)
  python scripts/generate_daily_report.py --type comprehensive
  python scripts/generate_daily_report.py --type pre_market    # 相容舊參數
  python scripts/generate_daily_report.py --type post_market   # 相容舊參數

流程：
  1. 從 Supabase 撈取過去 6 小時內最新 flash_news、最新 market_tickers 與當日重要 economic_events
  2. 呼叫 REPORT_MODEL_CHAIN（gemini-4-hydrogen -> gemini-3.8-flash -> flash-lite 保底）生成高資訊密度綜合報告
  3. 嚴格遵守台灣《證券投資信託及顧問法》合規護欄，upsert 寫入 daily_reports
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import (
    COMPLIANCE_SYSTEM_RULE,
    REPORT_MODEL_CHAIN,
    call_gemini_with_fallback,
    configure_logging,
    enforce_compliance_text,
    get_supabase_client,
    now_tw,
    slugify_ascii,
    warm_vercel_cache,
)

logger = configure_logging("generate_daily_report")


class DailyReportOutput(BaseModel):
    title: str = Field(
        description="具 SEO 吸引力的繁體中文標題（包含時段與核心焦點，例如「台美政治財金 6 小時綜合報告：...」）"
    )
    slug: str = Field(
        description="簡短英文 SEO slug 關鍵字（小寫英數與連字號，不含日期前綴）"
    )
    summary_bullets: list[str] = Field(
        min_length=3,
        max_length=5,
        description="3~5 點高資訊密度「30秒重點摘要」條列清單，適合讀者與 AI 搜尋引擎快速引用",
    )
    content_md: str = Field(
        description="完整繁體中文 Markdown 綜合報告，必須包含至少 2 個標準 GFM 管線表格（台美關鍵指標表＋台股受影響產業鏈整理表）與標準化個股寫法如 台積電 (2330.TW)"
    )


def fetch_report_context(supabase) -> dict[str, Any]:
    current = now_tw()
    since_6h = (current - timedelta(hours=6)).isoformat(timespec="seconds")
    today_ymd = current.strftime("%Y-%m-%d")
    day_start = f"{today_ymd}T00:00:00+08:00"
    day_end = f"{today_ymd}T23:59:59+08:00"

    # 1. 優先撈取過去 6 小時內新入庫的台美政治財金新聞（最多 25 則，依重要度與時間排序）
    news_res = (
        supabase.table("flash_news")
        .select(
            "published_at, title, content, tw_impact, importance, sentiment, tags, category, source_name"
        )
        .gte("published_at", since_6h)
        .order("importance", desc=True)
        .order("published_at", desc=True)
        .limit(25)
        .execute()
    )
    news_rows = news_res.data or []

    # 若過去 6 小時不足 5 則（例如深夜離峰），補齊最新 15 則新聞作為脈絡
    if len(news_rows) < 5:
        fallback_res = (
            supabase.table("flash_news")
            .select(
                "published_at, title, content, tw_impact, importance, sentiment, tags, category, source_name"
            )
            .order("published_at", desc=True)
            .limit(15)
            .execute()
        )
        news_rows = fallback_res.data or []

    # 精簡內文字數控制 TPM
    compact_news = [
        {
            "time": str(r.get("published_at", ""))[11:16],
            "imp": r.get("importance"),
            "cat": r.get("category"),
            "src": r.get("source_name"),
            "title": str(r.get("title", ""))[:80],
            "content": str(r.get("content", ""))[:180],
            "tw_impact": str(r.get("tw_impact", ""))[:160],
            "tags": r.get("tags") or [],
        }
        for r in news_rows
    ]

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
        "hour_bucket": f"{(current.hour // 6) * 6:02d}",
        "market_tickers": ticker_rows,
        "recent_6h_news": compact_news,
        "today_economic_events": event_rows,
    }


def generate_report_with_gemini(
    mode: str, context: dict[str, Any]
) -> DailyReportOutput | None:
    today_ymd = context["today_ymd"]
    hour_bucket = context["hour_bucket"]
    if mode == "pre_market":
        type_label = "台股盤前綜合報告"
    elif mode == "post_market":
        type_label = "台股盤後綜合報告"
    else:
        type_label = f"台美政治財金 6 小時綜合報告（{hour_bucket}:00 時段）"

    system_prompt = f"""你是台灣專業財經媒體「台股戰情 TW-Jin10」的首席財經主編，負責根據最新資料庫中的台美政治與財金新聞、即時指標與財經日曆，撰寫每 6 小時一篇的高資訊密度《{type_label}》。

{COMPLIANCE_SYSTEM_RULE}

【撰寫結構與 GEO 規範】
1. `summary_bullets`：必須提供 3~5 點精煉的「30 秒重點摘要」，每點包含具體數據、政策或台股產業鏈實體代號。
2. `content_md`：
   - 使用標準 Markdown 二級標題（`##`）分段：
     * `## 一、台美關鍵連動指標總覽`（必含標準 Markdown 管線表格，漲跌幅加上 `+`/`-` 符號）
     * `## 二、近 6 小時台美政治與財金焦點解析`（條列整合核心事件，涵蓋關稅／政策／科技股／重訊）
     * `## 三、受影響台股產業鏈總表`（必含標準 Markdown 管線表格：欄位為 `產業鏈族群 | 代表個股 | 核心驅動事件 | 客觀影響方向`）
     * `## 四、後續總經日曆與風險觀察`
   - 提及台灣個股時統一使用「公司名稱 (4碼代號.TW)」格式，例如 `台積電 (2330.TW)`、`鴻海 (2317.TW)`。
   - 嚴格依據輸入資料整理，切勿捏造未出現在輸入中的價格或數據。
3. `slug`：3~5 個簡短英文小寫關鍵字（連字號分隔，例如 `tsmc-tariff-ai-supply-chain`）。
"""

    user_prompt = (
        f"請依據以下從 Supabase 撈取的最新 6 小時台美政治財金資料庫內容，撰寫 {today_ymd} {hour_bucket}:00 的《{type_label}》：\n"
        + json.dumps(context, ensure_ascii=False, separators=(",", ":"))
    )

    return call_gemini_with_fallback(
        prompt=user_prompt,
        schema=DailyReportOutput,
        model_chain=REPORT_MODEL_CHAIN,
        system_instruction=system_prompt,
        temperature=0.3,
        logger=logger,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="根據最新資料庫每 6 小時生成台美政治財金綜合報告並寫入 Supabase daily_reports"
    )
    parser.add_argument(
        "--type",
        dest="report_type",
        default="comprehensive",
        choices=["comprehensive", "pre_market", "post_market"],
        help="報告類型：comprehensive（每 6 小時綜合報告，預設）或相容 pre_market / post_market",
    )
    args = parser.parse_args()

    supabase = get_supabase_client()
    logger.info("正在從 Supabase 撈取近 6 小時新聞、指標與日曆資料（mode=%s）...", args.report_type)
    context = fetch_report_context(supabase)

    logger.info(
        "撈取完成：指標 %d 筆、近 6 小時新聞 %d 則、今日日曆 %d 筆。送交 %s 生成綜合報告...",
        len(context["market_tickers"]),
        len(context["recent_6h_news"]),
        len(context["today_economic_events"]),
        REPORT_MODEL_CHAIN,
    )

    if (
        not context["market_tickers"]
        and not context["recent_6h_news"]
        and not context["today_economic_events"]
    ):
        logger.warning("資料庫目前無可用資料，略過本次報告生成。")
        return 1

    report = generate_report_with_gemini(args.report_type, context)
    if report is None:
        logger.error("REPORT_MODEL_CHAIN 全部模型皆限流或失敗，本次略過報告寫入。")
        return 1

    current = now_tw()
    today_ymd = context["today_ymd"]
    hour_bucket = context["hour_bucket"]

    # 資料庫 report_type 欄位約束為 pre_market | post_market，綜合報告依時段相容寫入，並以 slug 區分每 6 小時場次
    if args.report_type in ("pre_market", "post_market"):
        db_report_type = args.report_type
        slug_prefix = f"{today_ymd}-{args.report_type.replace('_', '-')}"
    else:
        db_report_type = "pre_market" if current.hour < 12 else "post_market"
        slug_prefix = f"{today_ymd}-{hour_bucket}h-comprehensive"

    short_kw = slugify_ascii(report.slug, date_prefix=today_ymd, fallback_suffix="report")
    short_kw = short_kw.removeprefix(f"{today_ymd}-")[:50].strip("-") or "summary"
    slug = f"{slug_prefix}-{short_kw}"

    clean_bullets = [
        enforce_compliance_text(str(b).strip()) or ""
        for b in report.summary_bullets[:5]
        if str(b).strip()
    ]

    row = {
        "slug": slug,
        "report_type": db_report_type,
        "title": enforce_compliance_text(report.title.strip()),
        "summary_bullets": clean_bullets,
        "content_md": enforce_compliance_text(report.content_md.strip()),
        "published_at": current.isoformat(timespec="seconds"),
    }

    supabase.table("daily_reports").upsert(row, on_conflict="slug").execute()
    logger.info(
        "已成功寫入 6 小時綜合報告至 Supabase daily_reports！標題：%s | 路由：/reports/%s",
        row["title"],
        slug,
    )
    warm_vercel_cache(logger, paths=("/",))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
