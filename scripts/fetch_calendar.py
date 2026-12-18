#!/usr/bin/env python3
"""
台股版金十數據 (TW-Jin10) — 台美日財經日曆與關鍵財報同步腳本
支援參數：
  --scope all|macro|earnings（預設 all）
  --dry-run（本機抓取與解析驗證，不呼叫 Gemini、不寫入 Supabase）

涵蓋模組：
1. [macro] ForexFactory 週曆：USD High/Medium + JPY High (BOJ 利率決議，event_key 統一為 boj_rate_{YYYYMMDD})
2. [macro] 央行官方日程種子 (scripts/data/central_banks.json) + 台灣央行 (CBC) 官網新聞稿與新年度預定日期偵測
3. [earnings] 美股關鍵科技股財報（Nasdaq 公開 API 主力 + yfinance.get_calendar() 核心 6 檔備援 + 選配 Finnhub EPS 實際值）
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import (
    CALENDAR_MODEL_CHAIN,
    COMPLIANCE_SYSTEM_RULE,
    DEFAULT_HEADERS,
    TW_TZ,
    US_TECH_CORE_FALLBACK,
    US_TECH_WATCHLIST,
    call_gemini_with_fallback,
    configure_logging,
    enforce_compliance_text,
    get_supabase_client,
    now_tw,
    safe_http_get,
    warm_vercel_cache,
)

logger = configure_logging("fetch_calendar")

FOREX_FACTORY_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
TRADINGVIEW_CALENDAR_URL = "https://economic-calendar.tradingview.com/events"
TRADINGVIEW_SCANNER_URL = "https://scanner.tradingview.com/america/scan"
CBC_NEWS_URL = "https://www.cbc.gov.tw/tw/lp-357-1.html"
NASDAQ_EARNINGS_URL = "https://api.nasdaq.com/api/calendar/earnings"
NASDAQ_SURPRISE_URL_TMPL = "https://api.nasdaq.com/api/company/{symbol}/earnings-surprise"
FINNHUB_EARNINGS_URL = "https://finnhub.io/api/v1/calendar/earnings"
CENTRAL_BANKS_JSON_PATH = Path(__file__).resolve().parent / "data" / "central_banks.json"

US_TECH_TV_EXCHANGE: dict[str, str] = {
    "TSM": "NYSE",
}

IMPACT_TO_STARS = {"High": 3, "Medium": 2}
BOJ_TITLE_KEYWORDS = ("boj", "policy rate", "monetary policy")


def _build_calendar_schema():
    from pydantic import BaseModel, Field

    class EnrichedCalendarEvent(BaseModel):
        event_key: str = Field(description="對應輸入的 event_key，不可更改")
        title: str = Field(
            description="台灣慣用繁體中文財經事件名稱，例如「美國 11 月核心 CPI 年增率」或「日本央行 (BOJ) 利率決議」"
        )
        tw_note: str = Field(
            description="1~2句簡短客觀說明此數據對台股資金、新台幣匯率或電子權值股的意義（嚴禁帶單）"
        )
        impact_label: Literal["bullish_tw", "bearish_tw", "neutral", "pending"] = Field(
            description="有公佈值時判定對台股影響：bullish_tw / bearish_tw / neutral；未公佈(actual_val為null)一律回傳 pending"
        )

    class BatchCalendarResponse(BaseModel):
        events: list[EnrichedCalendarEvent]

    BatchCalendarResponse.model_rebuild(
        _types_namespace={"EnrichedCalendarEvent": EnrichedCalendarEvent}
    )
    return BatchCalendarResponse


def _get_ny_tz():
    try:
        return ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=-5))


def _eastern_to_taipei_iso(us_date_ymd: str, hour: int, minute: int) -> str:
    """將美東日期與時間（America/New_York）精準轉換為台灣時間（Asia/Taipei, +08:00）"""
    y, m, d = (int(p) for p in us_date_ymd.split("-"))
    try:
        ny_tz = ZoneInfo("America/New_York")
        tp_tz = ZoneInfo("Asia/Taipei")
        dt_ny = datetime(y, m, d, hour, minute, 0, tzinfo=ny_tz)
        return dt_ny.astimezone(tp_tz).isoformat(timespec="seconds")
    except ZoneInfoNotFoundError:
        mar_first_wd = date(y, 3, 1).weekday()
        dst_start = date(y, 3, 1 + ((6 - mar_first_wd) % 7) + 7)
        nov_first_wd = date(y, 11, 1).weekday()
        dst_end = date(y, 11, 1 + ((6 - nov_first_wd) % 7))
        cur = date(y, m, d)
        offset_hours = -4 if dst_start <= cur < dst_end else -5
        dt_ny = datetime(
            y, m, d, hour, minute, 0, tzinfo=timezone(timedelta(hours=offset_hours))
        )
        return dt_ny.astimezone(TW_TZ).isoformat(timespec="seconds")


def make_us_event_key(date_ymd: str, raw_title: str) -> str:
    digest = hashlib.sha256(
        f"{date_ymd}|{raw_title.strip().lower()}".encode("utf-8")
    ).hexdigest()[:12]
    return f"{date_ymd}-us-{digest}"


def make_us_earnings_event_key(symbol: str, us_date_ymd: str) -> str:
    return f"us_earn_{symbol.upper()}_{us_date_ymd.replace('-', '')}"


def parse_ff_datetime(raw_date: str) -> tuple[str, str]:
    """將 ForexFactory ISO 時間轉為台灣時區 (UTC+8) ISO 字串與 YYYY-MM-DD 日期鍵"""
    dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
    dt_tw = dt.astimezone(TW_TZ)
    return dt_tw.isoformat(timespec="seconds"), dt_tw.strftime("%Y-%m-%d")


def clean_val(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("n/a", "none", "null", "--"):
        return None
    return s


def _format_tv_number(val: Any, unit: str | None, scale: str | None = None) -> str | None:
    if val is None:
        return None
    try:
        num = float(val)
        formatted = f"{num:g}"
    except (TypeError, ValueError):
        formatted = str(val).strip()
    if not formatted:
        return None

    scale_str = str(scale or "").strip()
    unit_str = str(unit or "").strip()
    if unit_str == "%":
        return f"{formatted}%"
    if scale_str:
        return f"{formatted}{scale_str}"
    if unit_str in ("$", "¥"):
        return f"{unit_str}{formatted}"
    return formatted


def _normalize_macro_title(title: str) -> str:
    t = title.lower()
    replacements = [
        ("core retail sales", "retail sales ex autos"),
        ("unemployment claims", "initial jobless claims"),
        ("philly fed", "philadelphia fed"),
        ("m/m", "mom"),
        ("y/y", "yoy"),
        ("q/q", "qoq"),
        ("prelim ", "preliminary "),
        ("revised ", "final "),
        ("uom ", "michigan "),
    ]
    for old, new in replacements:
        t = t.replace(old, new)
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def fetch_tradingview_calendar_events() -> list[dict[str, Any]]:
    """
    免費補齊實際公佈值 (actual_val)：
    ForexFactory 免費週曆 JSON 不含 actual 欄位，透過 TradingView 公開日曆 API（免 Key）
    抓取前後 7 天 US / TW / JP 事件，提供已公佈數據之 actual / forecast / previous。
    """
    today = now_tw().date()
    from_iso = f"{(today - timedelta(days=5)).strftime('%Y-%m-%d')}T00:00:00Z"
    to_iso = f"{(today + timedelta(days=5)).strftime('%Y-%m-%d')}T23:59:59Z"

    resp = safe_http_get(
        TRADINGVIEW_CALENDAR_URL,
        logger=logger,
        timeout=10,
        params={"from": from_iso, "to": to_iso, "countries": "US,JP,TW"},
        headers={
            "Origin": "https://www.tradingview.com",
            "Referer": "https://www.tradingview.com/",
        },
    )
    if resp is None:
        logger.warning("TradingView 公佈值 API 暫時無法存取，保留現有數值。")
        return []

    try:
        items = resp.json().get("result") or []
    except Exception as exc:
        logger.warning("解析 TradingView 日曆 JSON 失敗: %s", exc)
        return []

    parsed: list[dict[str, Any]] = []
    for ev in items:
        raw_date = str(ev.get("date") or "").strip()
        country = str(ev.get("country") or "").upper().strip()
        title = str(ev.get("title") or "").strip()
        if not raw_date or not country or not title:
            continue
        try:
            dt_utc = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
        except ValueError:
            continue

        unit = ev.get("unit")
        scale = ev.get("scale")
        parsed.append(
            {
                "country": country,
                "title": title,
                "norm_title": _normalize_macro_title(title),
                "dt_utc": dt_utc,
                "actual_val": _format_tv_number(ev.get("actual"), unit, scale),
                "forecast_val": _format_tv_number(ev.get("forecast"), unit, scale),
                "previous_val": _format_tv_number(ev.get("previous"), unit, scale),
                "raw_actual": ev.get("actual"),
                "raw_forecast": ev.get("forecast"),
            }
        )

    actual_count = sum(1 for e in parsed if e["actual_val"] is not None)
    logger.info(
        "TradingView 公開日曆抓取完成：共 %d 筆（其中 %d 筆已有實際公佈值）。",
        len(parsed),
        actual_count,
    )
    return parsed


def match_tradingview_actual(
    *,
    event_key: str,
    country: str,
    event_time_iso: str,
    raw_title: str,
    tv_events: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """依國別、公佈時間視窗與標準化標題，比對最符合的 TradingView 事件以取得 actual_val"""
    if not tv_events:
        return None
    try:
        target_dt = datetime.fromisoformat(event_time_iso).astimezone(timezone.utc)
    except ValueError:
        return None

    # 1. 台灣央行 / 日本央行利率決議專屬精準匹配（時間容許 ±6 小時）
    if event_key.startswith("cbc_rate_") or event_key.startswith("boj_rate_"):
        for ev in tv_events:
            if ev["country"] != country:
                continue
            if abs((ev["dt_utc"] - target_dt).total_seconds()) > 6 * 3600:
                continue
            if "interest rate" in ev["norm_title"]:
                return ev
        return None

    # 2. 美國總經數據匹配（時間容許 ±90 分鐘 + 標題相似度）
    norm_target = _normalize_macro_title(raw_title)
    target_tokens = set(norm_target.split())
    best_match: dict[str, Any] | None = None
    best_score = 0.0

    for ev in tv_events:
        if ev["country"] != country:
            continue
        if abs((ev["dt_utc"] - target_dt).total_seconds()) > 90 * 60:
            continue

        cand_norm = ev["norm_title"]
        if cand_norm == norm_target:
            return ev

        cand_tokens = set(cand_norm.split())
        if not target_tokens or not cand_tokens:
            continue

        # 防止 Core / Ex-Autos 與非 Core 互相誤配
        target_is_core = ("core" in target_tokens) or ("ex" in target_tokens)
        cand_is_core = ("core" in cand_tokens) or ("ex" in cand_tokens)
        if target_is_core != cand_is_core:
            continue

        overlap = len(target_tokens & cand_tokens)
        union = len(target_tokens | cand_tokens)
        score = overlap / union
        if score > best_score and score >= 0.55:
            best_score = score
            best_match = ev

    return best_match


def apply_tv_actuals_to_ff_items(
    ff_items: list[dict[str, Any]], tv_events: list[dict[str, Any]]
) -> int:
    """將 TradingView 已公佈之 actual_val 回填至 ForexFactory 事件清單"""
    matched_actuals = 0
    for item in ff_items:
        if item.get("actual_val") is not None:
            continue
        tv_match = match_tradingview_actual(
            event_key=item["event_key"],
            country=item["country"],
            event_time_iso=item["event_time"],
            raw_title=item["raw_title"],
            tv_events=tv_events,
        )
        if tv_match and tv_match["actual_val"] is not None:
            item["actual_val"] = tv_match["actual_val"]
            if not item.get("forecast_val") and tv_match.get("forecast_val"):
                item["forecast_val"] = tv_match["forecast_val"]
            if not item.get("previous_val") and tv_match.get("previous_val"):
                item["previous_val"] = tv_match["previous_val"]
            matched_actuals += 1
    logger.info("已透過 TradingView 成功補齊 %d 筆 ForexFactory 實際公佈值。", matched_actuals)
    return matched_actuals


# ============================================================================
# 1. ForexFactory 週曆：USD High/Medium + JPY High (BOJ 利率決議)
# ============================================================================
def fetch_ff_calendar_raw() -> list[dict[str, Any]]:
    logger.info("開始抓取 ForexFactory 本週財經日曆 JSON（USD + JPY BOJ）...")
    resp = safe_http_get(FOREX_FACTORY_URL, logger=logger)
    if resp is None:
        logger.warning("ForexFactory 日曆來源暫時無法存取，略過。")
        return []

    try:
        raw_events = resp.json()
    except Exception as exc:
        logger.warning("解析 ForexFactory JSON 失敗: %s", exc)
        return []

    if not isinstance(raw_events, list):
        logger.warning("ForexFactory 回傳格式非陣列，略過。")
        return []

    filtered: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    boj_count = 0

    for ev in raw_events:
        raw_country = str(ev.get("country", "")).upper().strip()
        impact = str(ev.get("impact", "")).strip()
        raw_title = str(ev.get("title", "")).strip()
        raw_date = str(ev.get("date", "")).strip()
        if not raw_title or not raw_date:
            continue

        is_usd = raw_country == "USD" and impact in IMPACT_TO_STARS
        is_boj = (
            raw_country == "JPY"
            and impact == "High"
            and any(kw in raw_title.lower() for kw in BOJ_TITLE_KEYWORDS)
        )
        if not (is_usd or is_boj):
            continue

        try:
            event_time_tw, date_ymd = parse_ff_datetime(raw_date)
        except Exception:
            continue

        if is_boj:
            event_key = f"boj_rate_{date_ymd.replace('-', '')}"
            country_code = "JP"
            importance = 3
            boj_count += 1
        else:
            event_key = make_us_event_key(date_ymd, raw_title)
            country_code = "US"
            importance = IMPACT_TO_STARS[impact]

        if event_key in seen_keys:
            continue
        seen_keys.add(event_key)

        filtered.append(
            {
                "event_key": event_key,
                "event_time": event_time_tw,
                "country": country_code,
                "raw_title": raw_title,
                "importance": importance,
                "previous_val": clean_val(ev.get("previous")),
                "forecast_val": clean_val(ev.get("forecast")),
                "actual_val": clean_val(ev.get("actual")),
            }
        )

    logger.info(
        "ForexFactory 篩選出 %d 筆重點事件（USD=%d、JPY BOJ=%d）。",
        len(filtered),
        len(filtered) - boj_count,
        boj_count,
    )
    return filtered


def enrich_ff_events_with_gemini(items: list[dict[str, Any]]) -> dict[str, Any]:
    BatchCalendarResponse = _build_calendar_schema()
    system_prompt = f"""你是台灣專業總經與美台日股市分析編輯，負責將美國與日本央行財經日曆事件翻譯為台灣投資人慣用的繁體中文財經術語，並提供客觀的台股連動解讀。

{COMPLIANCE_SYSTEM_RULE}

【翻譯與判定規則】
- 每個輸入事件都必須輸出對應相同 `event_key` 的結果。
- `title`：翻譯為台灣財經新聞常用名稱（例如 CPI、核心 PCE、非農就業、初領失業救濟金人數、ISM 製造業 PMI、FOMC 利率決議、日本央行 (BOJ) 利率決議）。
- `impact_label` 判定：
  - 若 `actual_val` 為 `null`（尚未公佈），`impact_label` **必須**為 `pending`。
  - 若 `actual_val` 已有數值：依據數據與 `forecast_val` 差異，客觀評估對美債殖利率、日圓匯率、費城半導體與台股風險偏好的歷史連動方向（`bullish_tw` 利多台股、`bearish_tw` 利空台股、`neutral` 符合預期或影響中性）。
"""
    user_prompt = (
        f"請批次處理以下 {len(items)} 筆財經日曆事件：\n"
        + json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    )

    parsed = call_gemini_with_fallback(
        prompt=user_prompt,
        schema=BatchCalendarResponse,
        model_chain=CALENDAR_MODEL_CHAIN,
        system_instruction=system_prompt,
        temperature=0.15,
        logger=logger,
    )
    if parsed is None:
        return {}
    return {ev.event_key: ev for ev in parsed.events}


def build_ff_event_rows(
    supabase, filtered: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if not filtered:
        return []

    keys = [e["event_key"] for e in filtered]
    existing_res = (
        supabase.table("economic_events")
        .select("event_key, title, tw_note, actual_val, impact_label")
        .in_("event_key", keys)
        .execute()
    )
    existing_map: dict[str, dict[str, Any]] = {
        str(r["event_key"]): r for r in (existing_res.data or [])
    }

    need_gemini: list[dict[str, Any]] = []
    for item in filtered:
        prev_row = existing_map.get(item["event_key"])
        if prev_row is None:
            need_gemini.append(item)
        else:
            old_actual = clean_val(prev_row.get("actual_val"))
            new_actual = item["actual_val"]
            if new_actual is not None and new_actual != old_actual:
                need_gemini.append(item)

    enriched_map: dict[str, Any] = {}
    if need_gemini:
        logger.info(
            "ForexFactory 日曆共有 %d 筆新事件或剛公佈數值，單次 Batch 送交 %s 翻譯與解讀...",
            len(need_gemini),
            CALENDAR_MODEL_CHAIN,
        )
        enriched_map = enrich_ff_events_with_gemini(need_gemini)
    else:
        logger.info("ForexFactory 日曆無新事件或新公佈值，略過 Gemini 呼叫。")

    rows: list[dict[str, Any]] = []
    for item in filtered:
        key = item["event_key"]
        prev_row = existing_map.get(key)
        ai = enriched_map.get(key)

        if ai is not None:
            title_zh = enforce_compliance_text(ai.title.strip()) or item["raw_title"]
            tw_note = enforce_compliance_text(ai.tw_note.strip())
            impact_label = "pending" if item["actual_val"] is None else ai.impact_label
        elif prev_row is not None:
            title_zh = str(prev_row.get("title") or item["raw_title"])
            tw_note = prev_row.get("tw_note")
            impact_label = (
                "pending"
                if item["actual_val"] is None
                else str(prev_row.get("impact_label") or "neutral")
            )
        else:
            title_zh = item["raw_title"]
            tw_note = None
            impact_label = "pending"

        rows.append(
            {
                "event_key": key,
                "event_time": item["event_time"],
                "country": item["country"],
                "title": title_zh,
                "importance": item["importance"],
                "previous_val": item["previous_val"],
                "forecast_val": item["forecast_val"],
                "actual_val": item["actual_val"],
                "impact_label": impact_label,
                "tw_note": tw_note,
            }
        )
    return rows


# ============================================================================
# 2. 台灣央行 (CBC) 與日本央行 (BOJ) 靜態官方日程 + 台灣央行官網偵測
# ============================================================================
def detect_cbc_official_notices() -> dict[str, Any]:
    """偵測台灣央行官網最新新聞稿與新年度預定日期公告 (timeout=10s，可安全降級)"""
    status: dict[str, Any] = {
        "today_press_release": False,
        "press_release_title": None,
        "next_year_schedule_notice": None,
    }
    resp = safe_http_get(CBC_NEWS_URL, logger=logger, timeout=10)
    if resp is None:
        logger.warning("台灣央行官網暫時無法存取，繼續沿用 central_banks.json 靜態日程。")
        return status

    try:
        html_text = resp.text
        anchors = re.findall(r"<a[^>]*>(.*?)</a>", html_text, flags=re.S | re.I)
        today_tw = now_tw()
        today_roc_year = today_tw.year - 1911
        next_roc_year = today_roc_year + 1

        for raw_a in anchors:
            text = re.sub(
                r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", raw_a))
            ).strip()
            if not text:
                continue

            if "中央銀行理監事聯席會議決議新聞稿" in text or (
                "理監事聯席會議決議" in text and "新聞稿" in text
            ):
                if not status["today_press_release"]:
                    status["today_press_release"] = True
                    status["press_release_title"] = text
                    logger.info("偵測到台灣央行理監事會議決議新聞稿：%s", text)

            if "預定日期" in text and (
                str(next_roc_year) in text or str(today_tw.year + 1) in text
            ):
                if not status["next_year_schedule_notice"]:
                    status["next_year_schedule_notice"] = text
                    logger.info(
                        "★★★ [維護提醒] 台灣央行官網已公告新年度會議預定日期，請更新 scripts/data/central_banks.json：%s ★★★",
                        text,
                    )
    except Exception as exc:
        logger.warning("解析台灣央行官網頁面異常（降級使用靜態日程）: %s", exc)

    return status


def load_central_bank_rows(
    ff_rows_by_key: dict[str, dict[str, Any]],
    cbc_notice: dict[str, Any],
    tv_events: list[dict[str, Any]] | None = None,
    window_days: int = 90,
) -> list[dict[str, Any]]:
    """載入 scripts/data/central_banks.json 中「昨日至未來 90 天內」的 CBC / BOJ 會議並合併 ForexFactory BOJ 數值"""
    if not CENTRAL_BANKS_JSON_PATH.exists():
        logger.warning("找不到 %s，略過央行靜態日程。", CENTRAL_BANKS_JSON_PATH)
        return []

    try:
        seed = json.loads(CENTRAL_BANKS_JSON_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("讀取 central_banks.json 失敗: %s", exc)
        return []

    today = now_tw().date()
    today_ymd = today.strftime("%Y-%m-%d")
    min_date = today - timedelta(days=1)
    max_date = today + timedelta(days=window_days)

    rows: list[dict[str, Any]] = []

    for item in seed.get("cbc", []):
        d_str = str(item.get("date", "")).strip()
        try:
            ev_date = date.fromisoformat(d_str)
        except ValueError:
            continue
        if not (min_date <= ev_date <= max_date):
            continue

        event_key = f"cbc_rate_{d_str.replace('-', '')}"
        time_tw = str(item.get("time_tw", "16:30")).strip()
        event_time_iso = f"{d_str}T{time_tw}:00+08:00"
        tw_note = str(item.get("tw_note", "")).strip()
        if d_str == today_ymd and cbc_notice.get("today_press_release"):
            tw_note = f"【央行已發布決議新聞稿】{tw_note}"

        tv_match = match_tradingview_actual(
            event_key=event_key,
            country="TW",
            event_time_iso=event_time_iso,
            raw_title="Interest Rate Decision",
            tv_events=tv_events or [],
        )
        prev_val = tv_match["previous_val"] if tv_match else None
        fcst_val = tv_match["forecast_val"] if tv_match else None
        act_val = tv_match["actual_val"] if tv_match else None
        impact_lbl = "pending"
        if act_val is not None:
            impact_lbl = "neutral"
            if tv_match and tv_match.get("raw_actual") is not None and tv_match.get("raw_forecast") is not None:
                diff = float(tv_match["raw_actual"]) - float(tv_match["raw_forecast"])
                # 利率低於預期偏鴿利多股市、高於預期偏鷹偏緊
                if diff < -0.01:
                    impact_lbl = "bullish_tw"
                elif diff > 0.01:
                    impact_lbl = "bearish_tw"

        rows.append(
            {
                "event_key": event_key,
                "event_time": event_time_iso,
                "country": "TW",
                "title": str(
                    item.get("title", "台灣央行 (CBC) 理監事聯席會議利率決議")
                ),
                "importance": 3,
                "previous_val": prev_val,
                "forecast_val": fcst_val,
                "actual_val": act_val,
                "impact_label": impact_lbl,
                "tw_note": tw_note,
            }
        )

    for item in seed.get("boj", []):
        d_str = str(item.get("date", "")).strip()
        try:
            ev_date = date.fromisoformat(d_str)
        except ValueError:
            continue
        if not (min_date <= ev_date <= max_date):
            continue

        event_key = f"boj_rate_{d_str.replace('-', '')}"
        time_tw = str(item.get("time_tw", "11:00")).strip()
        is_outlook = bool(item.get("outlook", False))
        default_title = (
            "日本央行 (BOJ) 利率決議（同步發布經濟展望報告）"
            if is_outlook
            else "日本央行 (BOJ) 利率決議"
        )
        title = str(item.get("title") or default_title)
        tw_note = str(item.get("tw_note") or "")
        if is_outlook and "展望報告" not in title:
            title = f"{title}（同步發布經濟展望報告）"
        if is_outlook and "展望報告" not in tw_note:
            tw_note = f"同步發布經濟展望報告；{tw_note}"

        ff_match = ff_rows_by_key.get(event_key)
        rows.append(
            {
                "event_key": event_key,
                "event_time": (
                    ff_match["event_time"] if ff_match else f"{d_str}T{time_tw}:00+08:00"
                ),
                "country": "JP",
                "title": title,
                "importance": 3,
                "previous_val": ff_match["previous_val"] if ff_match else None,
                "forecast_val": ff_match["forecast_val"] if ff_match else None,
                "actual_val": ff_match["actual_val"] if ff_match else None,
                "impact_label": ff_match["impact_label"] if ff_match else "pending",
                "tw_note": (
                    f"{tw_note} {ff_match['tw_note']}".strip()
                    if ff_match
                    and ff_match.get("tw_note")
                    and ff_match["tw_note"] not in tw_note
                    else tw_note
                ),
            }
        )

    logger.info(
        "央行日程種子載入完成（未來 %d 天內 CBC + BOJ 共 %d 場）。",
        window_days,
        len(rows),
    )
    return rows


# ============================================================================
# 3. 美股關鍵科技股財報（Nasdaq API 主力 + yfinance 備援 + 選配 Finnhub）
# ============================================================================
def fetch_nasdaq_earnings() -> tuple[dict[str, dict[str, Any]], int]:
    today = now_tw().date()
    nasdaq_headers = {
        **DEFAULT_HEADERS,
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/",
    }

    rows_by_key: dict[str, dict[str, Any]] = {}
    ok_days = 0
    consecutive_failures = 0

    for offset in range(-1, 15):
        target_date = (today + timedelta(days=offset)).strftime("%Y-%m-%d")
        if offset > -1:
            time.sleep(0.4)

        resp = safe_http_get(
            NASDAQ_EARNINGS_URL,
            logger=logger,
            timeout=6,
            params={"date": target_date},
            headers=nasdaq_headers,
        )
        if resp is None:
            consecutive_failures += 1
            if ok_days == 0 and consecutive_failures >= 2:
                logger.warning(
                    "Nasdaq API 連續 %d 次連線逾時或遭阻擋，提前熔斷並切換至 yfinance 備援。",
                    consecutive_failures,
                )
                break
            continue

        consecutive_failures = 0
        try:
            body = resp.json()
            data_rows = (body.get("data") or {}).get("rows") or []
            ok_days += 1
        except Exception as exc:
            logger.warning("解析 Nasdaq 財報 JSON 失敗 (%s): %s", target_date, exc)
            continue

        for item in data_rows:
            sym = str(item.get("symbol", "")).upper().strip()
            if sym not in US_TECH_WATCHLIST:
                continue

            meta = US_TECH_WATCHLIST[sym]
            raw_time_slot = str(item.get("time", "")).lower().strip()
            if raw_time_slot == "time-pre-market":
                event_time_tw = _eastern_to_taipei_iso(target_date, 8, 0)
                session_label = "盤前"
            elif raw_time_slot == "time-after-hours":
                event_time_tw = _eastern_to_taipei_iso(target_date, 16, 30)
                session_label = "盤後"
            else:
                event_time_tw = _eastern_to_taipei_iso(target_date, 16, 30)
                session_label = ""

            event_key = make_us_earnings_event_key(sym, target_date)
            title = (
                f"{meta['name']} ({sym}) 季度財報（{session_label}）"
                if session_label
                else f"{meta['name']} ({sym}) 季度財報"
            )

            rows_by_key[event_key] = {
                "event_key": event_key,
                "event_time": event_time_tw,
                "country": "US",
                "title": title,
                "importance": int(meta.get("importance", 3)),
                "previous_val": clean_val(item.get("lastYearEPS")),
                "forecast_val": clean_val(item.get("epsForecast")),
                "actual_val": None,
                "impact_label": "pending",
                "tw_note": meta["tw_note"],
            }

    logger.info(
        "美股財報【Nasdaq API】掃描完成（成功 %d/16 天），命中關鍵科技股 %d 場。",
        ok_days,
        len(rows_by_key),
    )
    return rows_by_key, ok_days


def fetch_yfinance_earnings_fallback() -> dict[str, dict[str, Any]]:
    try:
        import yfinance as yf
    except ImportError:
        logger.warning("未安裝 yfinance，略過美股財報備援抓取。")
        return {}

    rows_by_key: dict[str, dict[str, Any]] = {}
    for sym in US_TECH_CORE_FALLBACK:
        meta = US_TECH_WATCHLIST[sym]
        try:
            cal = yf.Ticker(sym).get_calendar()
            if not isinstance(cal, dict):
                continue

            earn_dates = cal.get("Earnings Date")
            dt_obj = earn_dates[0] if isinstance(earn_dates, list) and earn_dates else earn_dates
            if dt_obj is None:
                continue

            if isinstance(dt_obj, (datetime, date)):
                us_date_ymd = dt_obj.strftime("%Y-%m-%d")
            else:
                us_date_ymd = str(dt_obj)[:10]

            if not re.match(r"^\d{4}-\d{2}-\d{2}$", us_date_ymd):
                continue

            eps_avg = cal.get("Earnings Average")
            # 關鍵防呆：若財報日已過（<= 今日），Yahoo Finance 的 Earnings Average 通常已捲動至「下一季」預估，
            # 不可用來覆蓋本季預期（例如 MU 12/17 公佈後 yfinance 會回傳下季 $42.25 而非本季 $38.22）
            ev_date_obj = date.fromisoformat(us_date_ymd)
            forecast_val = (
                f"${float(eps_avg):.2f}"
                if (eps_avg is not None and ev_date_obj > now_tw().date())
                else None
            )
            event_key = make_us_earnings_event_key(sym, us_date_ymd)

            rows_by_key[event_key] = {
                "event_key": event_key,
                "event_time": _eastern_to_taipei_iso(us_date_ymd, 16, 30),
                "country": "US",
                "title": f"{meta['name']} ({sym}) 季度財報",
                "importance": int(meta.get("importance", 3)),
                "previous_val": None,
                "forecast_val": forecast_val,
                "actual_val": None,
                "impact_label": "pending",
                "tw_note": meta["tw_note"],
            }
        except Exception as exc:
            logger.warning("yfinance 備援抓取 %s 財報日失敗（略過）: %s", sym, exc)

    logger.info("美股財報【yfinance 備援】補齊核心科技股 %d 場。", len(rows_by_key))
    return rows_by_key


def enrich_earnings_with_finnhub(rows_by_key: dict[str, dict[str, Any]]) -> None:
    api_key = os.environ.get("FINNHUB_API_KEY", "").strip()
    if not api_key:
        return

    today = now_tw().date()
    from_ymd = (today - timedelta(days=1)).strftime("%Y-%m-%d")
    to_ymd = (today + timedelta(days=14)).strftime("%Y-%m-%d")

    resp = safe_http_get(
        FINNHUB_EARNINGS_URL,
        logger=logger,
        timeout=10,
        params={"from": from_ymd, "to": to_ymd, "token": api_key},
    )
    if resp is None:
        return

    try:
        items = resp.json().get("earningsCalendar") or []
    except Exception as exc:
        logger.warning("解析 Finnhub 財報 JSON 失敗: %s", exc)
        return

    updated = 0
    for item in items:
        sym = str(item.get("symbol", "")).upper().strip()
        us_date = str(item.get("date", "")).strip()
        if sym not in US_TECH_WATCHLIST or not re.match(r"^\d{4}-\d{2}-\d{2}$", us_date):
            continue

        meta = US_TECH_WATCHLIST[sym]
        event_key = make_us_earnings_event_key(sym, us_date)
        eps_actual = item.get("epsActual")
        eps_est = item.get("epsEstimate")

        actual_str = f"${float(eps_actual):.2f}" if eps_actual is not None else None
        est_str = f"${float(eps_est):.2f}" if eps_est is not None else None

        impact_label = "pending"
        if eps_actual is not None and eps_est is not None:
            diff = float(eps_actual) - float(eps_est)
            if diff > 0.01:
                impact_label = "bullish_tw"
            elif diff < -0.01:
                impact_label = "bearish_tw"
            else:
                impact_label = "neutral"
        elif eps_actual is not None:
            impact_label = "neutral"

        if event_key in rows_by_key:
            if est_str and not rows_by_key[event_key].get("forecast_val"):
                rows_by_key[event_key]["forecast_val"] = est_str
            if actual_str is not None:
                rows_by_key[event_key]["actual_val"] = actual_str
                rows_by_key[event_key]["impact_label"] = impact_label
            updated += 1
        else:
            hour_slot = str(item.get("hour", "")).lower().strip()
            et_hour, et_min = (8, 0) if hour_slot == "bmo" else (16, 30)
            session = "盤前" if hour_slot == "bmo" else ("盤後" if hour_slot == "amc" else "")
            rows_by_key[event_key] = {
                "event_key": event_key,
                "event_time": _eastern_to_taipei_iso(us_date, et_hour, et_min),
                "country": "US",
                "title": (
                    f"{meta['name']} ({sym}) 季度財報（{session}）"
                    if session
                    else f"{meta['name']} ({sym}) 季度財報"
                ),
                "importance": int(meta.get("importance", 3)),
                "previous_val": None,
                "forecast_val": est_str,
                "actual_val": actual_str,
                "impact_label": impact_label,
                "tw_note": meta["tw_note"],
            }
            updated += 1

    logger.info("美股財報【Finnhub 增強】已補齊／更新 %d 筆關鍵科技股財報數據。", updated)


def _parse_usd_number(val: str | None) -> float | None:
    if not val:
        return None
    cleaned = re.sub(r"[^0-9.\-]", "", str(val))
    try:
        return float(cleaned)
    except ValueError:
        return None


def _compute_eps_impact(actual_str: str | None, forecast_str: str | None) -> str:
    if actual_str is None:
        return "pending"
    act = _parse_usd_number(actual_str)
    fcst = _parse_usd_number(forecast_str)
    if act is None or fcst is None:
        return "neutral"
    diff = act - fcst
    if diff > 0.01:
        return "bullish_tw"
    if diff < -0.01:
        return "bearish_tw"
    return "neutral"


def fetch_nasdaq_prior_quarter_eps(symbol: str) -> str | None:
    """當股票剛公佈本季財報時，從 Nasdaq earnings-surprise 查詢上一季實際 EPS 作為前值"""
    nasdaq_headers = {
        **DEFAULT_HEADERS,
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/",
    }
    resp = safe_http_get(
        NASDAQ_SURPRISE_URL_TMPL.format(symbol=symbol.upper()),
        logger=logger,
        timeout=6,
        headers=nasdaq_headers,
    )
    if resp is None:
        return None
    try:
        rows = (
            ((resp.json().get("data") or {}).get("earningsSurpriseTable") or {}).get(
                "rows"
            )
            or []
        )
        if rows and rows[0].get("eps") is not None:
            return f"${float(rows[0]['eps']):.2f}"
    except Exception:
        return None
    return None


def fetch_tradingview_earnings_snapshot() -> dict[str, dict[str, Any]]:
    """單次 POST TradingView 免費 Scanner API，取得 15 檔美股關鍵科技股最新公佈 EPS 與下季預期 EPS"""
    tickers = [
        f"{US_TECH_TV_EXCHANGE.get(sym, 'NASDAQ')}:{sym}"
        for sym in US_TECH_WATCHLIST
    ]
    payload = {
        "symbols": {"tickers": tickers},
        "columns": [
            "name",
            "earnings_per_share_fq",
            "earnings_per_share_forecast_next_fq",
            "earnings_release_date",
            "earnings_release_next_date",
        ],
    }
    try:
        resp = requests.post(
            TRADINGVIEW_SCANNER_URL,
            json=payload,
            headers={**DEFAULT_HEADERS, "Content-Type": "application/json"},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json().get("data") or []
    except Exception as exc:
        logger.warning("TradingView 財報 Scanner 查詢失敗（略過）: %s", exc)
        return {}

    snapshot: dict[str, dict[str, Any]] = {}
    for row in data:
        cols = row.get("d") or []
        if len(cols) < 5:
            continue
        sym = str(cols[0] or "").upper().strip()
        if sym not in US_TECH_WATCHLIST:
            continue
        snapshot[sym] = {
            "latest_eps": float(cols[1]) if cols[1] is not None else None,
            "next_forecast_eps": float(cols[2]) if cols[2] is not None else None,
            "last_release_ts": int(cols[3]) if cols[3] is not None else None,
            "next_release_ts": int(cols[4]) if cols[4] is not None else None,
        }

    logger.info(
        "美股財報【TradingView Scanner】成功取得 %d/%d 檔科技股 EPS 實際值與預期值。",
        len(snapshot),
        len(US_TECH_WATCHLIST),
    )
    return snapshot


def enrich_earnings_with_tradingview(
    rows_by_key: dict[str, dict[str, Any]],
    tv_snapshot: dict[str, dict[str, Any]],
) -> None:
    """
    以 TradingView 統一口徑（Non-GAAP EPS）精準補齊：
    1. 近 7 天剛公佈的財報：補上 actual_val、保留原本本季 forecast_val（絕不用下季預期覆蓋）、
       從 Nasdaq 補上上一季 previous_val，並自動判定 bullish_tw / bearish_tw / neutral。
    2. 未來 90 天內即將公佈的 15 檔關鍵科技股財報：補上 previous_val（最新一季實際 EPS）
       與一致口徑之 forecast_val（下季市場預期 EPS）。
    """
    if not tv_snapshot:
        return

    today = now_tw().date()
    ny_tz = _get_ny_tz()

    # 1. 先檢視 rows_by_key 中已存在事件（例如 Nasdaq 抓到的昨日或未來 14 天事件）
    matched_recent_syms: set[str] = set()
    matched_future_syms: set[str] = set()

    for event_key, row in list(rows_by_key.items()):
        m = re.match(r"^us_earn_([A-Z0-9]+)_(\d{8})$", event_key)
        if not m:
            continue
        sym, ymd = m.group(1), m.group(2)
        tv = tv_snapshot.get(sym)
        if not tv:
            continue

        ev_date = date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8]))
        last_ts = tv.get("last_release_ts")
        last_date_ny = (
            datetime.fromtimestamp(last_ts, tz=timezone.utc).astimezone(ny_tz).date()
            if last_ts
            else None
        )

        # 判斷是否為「剛剛公佈完畢」的這一季（發佈日與事件日誤差 <= 2 天）
        if last_date_ny and abs((ev_date - last_date_ny).days) <= 2 and tv["latest_eps"] is not None:
            matched_recent_syms.add(sym)
            actual_str = f"${tv['latest_eps']:.2f}"
            row["actual_val"] = actual_str
            # 確保 previous_val 是上一季實際 EPS（不是去年同期或 null）
            prior_eps = fetch_nasdaq_prior_quarter_eps(sym)
            if prior_eps:
                row["previous_val"] = prior_eps
            row["impact_label"] = _compute_eps_impact(actual_str, row.get("forecast_val"))
        elif ev_date >= today:
            matched_future_syms.add(sym)
            if tv["latest_eps"] is not None:
                row["previous_val"] = f"${tv['latest_eps']:.2f}"
            if tv["next_forecast_eps"] is not None:
                row["forecast_val"] = f"${tv['next_forecast_eps']:.2f}"
            row["actual_val"] = None
            row["impact_label"] = "pending"

    # 2. 補齊近 7 天剛公佈、或未來 90 天內將公佈但 Nasdaq 14 天視窗未涵蓋的 15 檔關鍵科技股
    for sym, tv in tv_snapshot.items():
        meta = US_TECH_WATCHLIST[sym]

        # 2a. 近 7 天內剛公佈的財報（補上 actual_val）
        last_ts = tv.get("last_release_ts")
        if last_ts and sym not in matched_recent_syms and tv["latest_eps"] is not None:
            last_dt_ny = datetime.fromtimestamp(last_ts, tz=timezone.utc).astimezone(ny_tz)
            if 0 <= (today - last_dt_ny.date()).days <= 7:
                us_ymd = last_dt_ny.strftime("%Y-%m-%d")
                event_key = make_us_earnings_event_key(sym, us_ymd)
                if event_key not in rows_by_key:
                    actual_str = f"${tv['latest_eps']:.2f}"
                    prior_eps = fetch_nasdaq_prior_quarter_eps(sym)
                    event_time_tw = last_dt_ny.astimezone(TW_TZ).isoformat(timespec="seconds")
                    rows_by_key[event_key] = {
                        "event_key": event_key,
                        "event_time": event_time_tw,
                        "country": "US",
                        "title": f"{meta['name']} ({sym}) 季度財報",
                        "importance": int(meta.get("importance", 3)),
                        "previous_val": prior_eps,
                        "forecast_val": None,
                        "actual_val": actual_str,
                        "impact_label": "neutral",
                        "tw_note": meta["tw_note"],
                    }

        # 2b. 未來 90 天內即將公佈的財報（補齊前值＋下季預期）
        next_ts = tv.get("next_release_ts")
        if next_ts and sym not in matched_future_syms:
            next_dt_ny = datetime.fromtimestamp(next_ts, tz=timezone.utc).astimezone(ny_tz)
            days_ahead = (next_dt_ny.date() - today).days
            if 0 <= days_ahead <= 90:
                us_ymd = next_dt_ny.strftime("%Y-%m-%d")
                event_key = make_us_earnings_event_key(sym, us_ymd)
                if event_key not in rows_by_key:
                    rows_by_key[event_key] = {
                        "event_key": event_key,
                        "event_time": _eastern_to_taipei_iso(us_ymd, 16, 30),
                        "country": "US",
                        "title": f"{meta['name']} ({sym}) 季度財報",
                        "importance": int(meta.get("importance", 3)),
                        "previous_val": (
                            f"${tv['latest_eps']:.2f}" if tv["latest_eps"] is not None else None
                        ),
                        "forecast_val": (
                            f"${tv['next_forecast_eps']:.2f}"
                            if tv["next_forecast_eps"] is not None
                            else None
                        ),
                        "actual_val": None,
                        "impact_label": "pending",
                        "tw_note": meta["tw_note"],
                    }


def collect_us_tech_earnings_rows() -> list[dict[str, Any]]:
    rows_by_key, ok_days = fetch_nasdaq_earnings()
    if ok_days == 0:
        logger.warning("Nasdaq 財報 API 全數失敗或遭限流，啟動 yfinance 核心 6 檔備援...")
        rows_by_key = fetch_yfinance_earnings_fallback()
    tv_snapshot = fetch_tradingview_earnings_snapshot()
    enrich_earnings_with_tradingview(rows_by_key, tv_snapshot)
    enrich_earnings_with_finnhub(rows_by_key)
    return list(rows_by_key.values())


# ============================================================================
# Main Entrypoint
# ============================================================================
def main() -> int:
    parser = argparse.ArgumentParser(
        description="同步台美日總經日曆、央行利率決議與美股關鍵科技股財報至 Supabase"
    )
    parser.add_argument(
        "--scope",
        choices=["all", "macro", "earnings"],
        default="all",
        help="同步範圍：all（全部）、macro（總經與央行）、earnings（美股科技股財報）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="僅執行本機抓取與解析測試（不呼叫 Gemini、不寫入 Supabase）",
    )
    args = parser.parse_args()

    run_macro = args.scope in ("all", "macro")
    run_earnings = args.scope in ("all", "earnings")

    ff_filtered: list[dict[str, Any]] = []
    tv_events: list[dict[str, Any]] = []
    cbc_notice: dict[str, Any] = {}
    earnings_rows: list[dict[str, Any]] = []

    if run_macro:
        ff_filtered = fetch_ff_calendar_raw()
        tv_events = fetch_tradingview_calendar_events()
        apply_tv_actuals_to_ff_items(ff_filtered, tv_events)
        cbc_notice = detect_cbc_official_notices()

    if run_earnings:
        earnings_rows = collect_us_tech_earnings_rows()

    if args.dry_run:
        ff_preview_by_key = {
            item["event_key"]: {
                "event_key": item["event_key"],
                "event_time": item["event_time"],
                "country": item["country"],
                "title": item["raw_title"],
                "importance": item["importance"],
                "previous_val": item["previous_val"],
                "forecast_val": item["forecast_val"],
                "actual_val": item["actual_val"],
                "impact_label": "pending" if item["actual_val"] is None else "neutral",
                "tw_note": None,
            }
            for item in ff_filtered
        }
        cb_rows = (
            load_central_bank_rows(ff_preview_by_key, cbc_notice, tv_events)
            if run_macro
            else []
        )

        print(f"\n=== [DRY-RUN] fetch_calendar.py (--scope {args.scope}) 抓取摘要 ===")
        if run_macro:
            print(f"1. ForexFactory + TradingView 公佈值 ({len(ff_filtered)} 筆)：")
            for ev in ff_filtered:
                print(
                    f"   - [{ev['event_key']}] {ev['raw_title']} | 前值={ev['previous_val']} 預期={ev['forecast_val']} 公佈={ev['actual_val']}"
                )
            print(f"2. 央行日程種子 (CBC + BOJ 未來90天：{len(cb_rows)} 筆)：")
            for cb in cb_rows[:4]:
                print(
                    f"   - [{cb['event_key']}] {cb['event_time']} | {cb['country']} {cb['importance']}★ | {cb['title']} | 前值={cb['previous_val']} 預期={cb['forecast_val']} 公佈={cb['actual_val']}"
                )
        if run_earnings:
            print(f"3. 美股關鍵科技股財報 (含近7天公佈值＋未來90天)：{len(earnings_rows)} 筆")
            for er in sorted(earnings_rows, key=lambda x: x["event_time"])[:15]:
                print(
                    f"   - [{er['event_key']}] {er['event_time']} | {er['importance']}★ | {er['title']} | 前值={er['previous_val']} 預期={er['forecast_val']} 公佈={er['actual_val']} ({er['impact_label']})"
                )
        return 0

    supabase = get_supabase_client()
    merged_by_key: dict[str, dict[str, Any]] = {}

    if run_macro:
        ff_rows = build_ff_event_rows(supabase, ff_filtered)
        ff_by_key = {row["event_key"]: row for row in ff_rows}
        for row in ff_rows:
            merged_by_key[row["event_key"]] = row

        cb_rows = load_central_bank_rows(ff_by_key, cbc_notice, tv_events)
        for row in cb_rows:
            merged_by_key[row["event_key"]] = row

    if run_earnings:
        # 查詢資料庫既有 us_earn_% 紀錄，避免已公佈財報在 Nasdaq 逾時時被清空 previous_val / forecast_val
        earn_keys = [row["event_key"] for row in earnings_rows]
        existing_earn_map: dict[str, dict[str, Any]] = {}
        if earn_keys:
            ex_res = (
                supabase.table("economic_events")
                .select("event_key, previous_val, forecast_val, actual_val")
                .in_("event_key", earn_keys)
                .execute()
            )
            existing_earn_map = {
                str(r["event_key"]): r for r in (ex_res.data or [])
            }

        for row in earnings_rows:
            prev_db = existing_earn_map.get(row["event_key"])
            if prev_db:
                # 若該場財報已經有公佈值 (actual_val)，鎖定既有的前值／預期／公佈值，避免後續備援誤覆蓋
                if prev_db.get("actual_val") and prev_db.get("forecast_val"):
                    row["previous_val"] = prev_db.get("previous_val") or row.get("previous_val")
                    row["forecast_val"] = prev_db["forecast_val"]
                    row["actual_val"] = prev_db["actual_val"]
                else:
                    if not row.get("previous_val") and prev_db.get("previous_val"):
                        row["previous_val"] = prev_db["previous_val"]
                    if not row.get("forecast_val") and prev_db.get("forecast_val"):
                        row["forecast_val"] = prev_db["forecast_val"]
                    if not row.get("actual_val") and prev_db.get("actual_val"):
                        row["actual_val"] = prev_db["actual_val"]
                if row.get("actual_val"):
                    row["impact_label"] = _compute_eps_impact(
                        row.get("actual_val"), row.get("forecast_val")
                    )
            merged_by_key[row["event_key"]] = row

    all_rows = list(merged_by_key.values())
    if not all_rows:
        logger.info("本次無可寫入之財經日曆事件。")
        return 0

    for start in range(0, len(all_rows), 200):
        batch = all_rows[start : start + 200]
        supabase.table("economic_events").upsert(
            batch, on_conflict="event_key"
        ).execute()

    logger.info(
        "已成功 upsert %d 筆事件至 Supabase economic_events（scope=%s）。",
        len(all_rows),
        args.scope,
    )
    warm_vercel_cache(logger, paths=("/", "/calendar"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
