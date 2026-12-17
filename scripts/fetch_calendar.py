#!/usr/bin/env python3
"""
台股版金十數據 (TW-Jin10) — 台美日財經日曆與關鍵財報同步腳本
支援參數：
  --scope all|macro|earnings（預設 all）
  --dry-run（本機抓取與解析驗證，不呼叫 Gemini、不寫入 Supabase）

涵蓋模組：
1. [macro] ForexFactory 週曆：USD High/Medium + JPY High (BOJ 利率決議，event_key 統一為 boj_rate_{YYYYMMDD})
2. [macro] 央行官方日程種子 (scripts/data/central_banks.json) + 台灣央行 (CBC) 官網新聞稿與新年度預定日期偵測
3. [macro] 台股上市櫃法說會雙軌抓取（軌道 A：TWSE/TPEx OpenAPI + 軌道 B：MOPSOV 備援）
4. [earnings] 美股關鍵科技股財報（Nasdaq 公開 API 主力 + yfinance.get_calendar() 核心 6 檔備援 + 選配 Finnhub EPS 實際值）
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
    COMPLIANCE_SYSTEM_RULE,
    DEFAULT_HEADERS,
    GEMINI_MODEL,
    TW_BLUE_CHIP_CODES,
    TW_TZ,
    US_TECH_CORE_FALLBACK,
    US_TECH_WATCHLIST,
    configure_logging,
    enforce_compliance_text,
    fetch_tw_mops_announcements,
    get_gemini_client,
    get_supabase_client,
    now_tw,
    parse_roc_datetime,
    safe_http_get,
)

logger = configure_logging("fetch_calendar")

FOREX_FACTORY_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
MOPSOV_CONF_URL = "https://mopsov.twse.com.tw/mops/web/ajax_t100sb02_1"
CBC_NEWS_URL = "https://www.cbc.gov.tw/tw/lp-357-1.html"
NASDAQ_EARNINGS_URL = "https://api.nasdaq.com/api/calendar/earnings"
FINNHUB_EARNINGS_URL = "https://finnhub.io/api/v1/calendar/earnings"
CENTRAL_BANKS_JSON_PATH = Path(__file__).resolve().parent / "data" / "central_banks.json"

IMPACT_TO_STARS = {"High": 3, "Medium": 2}
TW_CONF_KEYWORDS = ("法人說明會", "法說會", "業績發表會")
BOJ_TITLE_KEYWORDS = ("boj", "policy rate", "monetary policy")


def _build_calendar_schemas():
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

    class ExtractedTwConference(BaseModel):
        index: int = Field(description="對應輸入公告的 index 編號")
        conf_date: str = Field(
            description="從公告內文萃取出的確切召開日期，格式必須為 YYYY-MM-DD（西元年）"
        )
        conf_time: str = Field(
            default="14:30",
            description="從公告內文萃取出的召開時間（24小時制 HH:MM），若內文未註明請預設回傳 14:30",
        )
        tw_note: str = Field(
            description="一句話客觀說明該場法說會的市場觀察重點（例如法說主題、財報或產業展望焦點，嚴禁帶單）"
        )

    class BatchTwConferenceResponse(BaseModel):
        conferences: list[ExtractedTwConference]

    BatchCalendarResponse.model_rebuild(
        _types_namespace={"EnrichedCalendarEvent": EnrichedCalendarEvent}
    )
    BatchTwConferenceResponse.model_rebuild(
        _types_namespace={"ExtractedTwConference": ExtractedTwConference}
    )
    return BatchCalendarResponse, BatchTwConferenceResponse


def _eastern_to_taipei_iso(us_date_ymd: str, hour: int, minute: int) -> str:
    """
    將美東日期與時間（America/New_York）精準轉換為台灣時間（Asia/Taipei, +08:00）。
    若本機環境未安裝 tzdata，則自動改用美東日光節約時間規則（3月第2個週日～11月第1個週日）換算，絕不中斷。
    """
    y, m, d = (int(p) for p in us_date_ymd.split("-"))
    try:
        ny_tz = ZoneInfo("America/New_York")
        tp_tz = ZoneInfo("Asia/Taipei")
        dt_ny = datetime(y, m, d, hour, minute, 0, tzinfo=ny_tz)
        return dt_ny.astimezone(tp_tz).isoformat(timespec="seconds")
    except ZoneInfoNotFoundError:
        # 美國夏令時間（EDT, UTC-4）：3月第二個週日 ~ 11月第一個週日；其餘為 EST (UTC-5)
        mar_first_wd = date(y, 3, 1).weekday()  # 0=Mon..6=Sun
        dst_start = date(y, 3, 1 + ((6 - mar_first_wd) % 7) + 7)
        nov_first_wd = date(y, 11, 1).weekday()
        dst_end = date(y, 11, 1 + ((6 - nov_first_wd) % 7))
        cur = date(y, m, d)
        offset_hours = -4 if dst_start <= cur < dst_end else -5
        dt_ny = datetime(y, m, d, hour, minute, 0, tzinfo=timezone(timedelta(hours=offset_hours)))
        return dt_ny.astimezone(TW_TZ).isoformat(timespec="seconds")


def make_us_event_key(date_ymd: str, raw_title: str) -> str:
    digest = hashlib.sha256(
        f"{date_ymd}|{raw_title.strip().lower()}".encode("utf-8")
    ).hexdigest()[:12]
    return f"{date_ymd}-us-{digest}"


def make_tw_conf_event_key(code: str, yyyymmdd: str) -> str:
    return f"tw_conf_{code.strip()}_{yyyymmdd}"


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


def extract_date_time_fallback(text: str, fallback_iso: str) -> tuple[str, str]:
    """從法說會公告內文以正則萃取召開日期與時間（供 --dry-run 或 Gemini 遺漏時備援）"""
    conf_date: str | None = None
    conf_time = "14:30"

    m_roc = re.search(r"(1\d{2})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})", text)
    if m_roc:
        y = int(m_roc.group(1)) + 1911
        mo = int(m_roc.group(2))
        d = int(m_roc.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            conf_date = f"{y:04d}-{mo:02d}-{d:02d}"

    if not conf_date:
        m_ad = re.search(r"(20\d{2})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})", text)
        if m_ad:
            y, mo, d = int(m_ad.group(1)), int(m_ad.group(2)), int(m_ad.group(3))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                conf_date = f"{y:04d}-{mo:02d}-{d:02d}"

    m_time = re.search(r"(\d{1,2})\s*[:：時]\s*(\d{2})", text)
    if m_time:
        hh, mm = int(m_time.group(1)), int(m_time.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            conf_time = f"{hh:02d}:{mm:02d}"

    if not conf_date:
        conf_date = fallback_iso[:10]

    return conf_date, conf_time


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
            # 關鍵防呆：BOJ 利率決議統一轉為 boj_rate_{YYYYMMDD}，與 central_banks.json 自動合併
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
    from google.genai import types

    BatchCalendarResponse, _ = _build_calendar_schemas()
    client = get_gemini_client()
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
        + json.dumps(items, ensure_ascii=False)
    )

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=user_prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=BatchCalendarResponse,
            temperature=0.15,
        ),
    )

    parsed = BatchCalendarResponse.model_validate_json(response.text)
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
            "ForexFactory 日曆共有 %d 筆新事件或剛公佈數值，批次送交 %s 翻譯與解讀...",
            len(need_gemini),
            GEMINI_MODEL,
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
    """
    偵測台灣央行官網最新新聞稿 (timeout=10s，可安全降級)：
    1. 若偵測到當日「中央銀行理監事聯席會議決議新聞稿」，回傳標記供更新 cbc_rate_{YYYYMMDD}
    2. 若偵測到新年度「預定日期」公告（如 116 年），印出顯眼 INFO log 提示維護者更新 central_banks.json
    """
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
            text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", raw_a))).strip()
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
    window_days: int = 90,
) -> list[dict[str, Any]]:
    """
    載入 scripts/data/central_banks.json 中「昨日至未來 90 天內」的 CBC / BOJ 會議，
    並與 ForexFactory BOJ 事件依 event_key 自動合併（保留前值／預期／公佈值與展望報告標記）。
    """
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

    # 1. 台灣央行 (CBC)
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
        tw_note = str(item.get("tw_note", "")).strip()
        if d_str == today_ymd and cbc_notice.get("today_press_release"):
            tw_note = f"【央行已發布決議新聞稿】{tw_note}"

        rows.append(
            {
                "event_key": event_key,
                "event_time": f"{d_str}T{time_tw}:00+08:00",
                "country": "TW",
                "title": str(item.get("title", "台灣央行 (CBC) 理監事聯席會議利率決議")),
                "importance": 3,
                "previous_val": None,
                "forecast_val": None,
                "actual_val": None,
                "impact_label": "pending",
                "tw_note": tw_note,
            }
        )

    # 2. 日本央行 (BOJ) — 與 ForexFactory 動態數值合併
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
                "event_time": ff_match["event_time"] if ff_match else f"{d_str}T{time_tw}:00+08:00",
                "country": "JP",
                "title": title,
                "importance": 3,
                "previous_val": ff_match["previous_val"] if ff_match else None,
                "forecast_val": ff_match["forecast_val"] if ff_match else None,
                "actual_val": ff_match["actual_val"] if ff_match else None,
                "impact_label": ff_match["impact_label"] if ff_match else "pending",
                "tw_note": (
                    f"{tw_note} {ff_match['tw_note']}".strip()
                    if ff_match and ff_match.get("tw_note") and ff_match["tw_note"] not in tw_note
                    else tw_note
                ),
            }
        )

    logger.info("央行日程種子載入完成（未來 %d 天內 CBC + BOJ 共 %d 場）。", window_days, len(rows))
    return rows


# ============================================================================
# 3. 台股法說會雙軌抓取（軌道 A：上市櫃 OpenAPI 重訊 + 軌道 B：MOPSOV 備援）
# ============================================================================
def fetch_tw_conferences_track_a() -> list[dict[str, str]]:
    announcements, _ = fetch_tw_mops_announcements(logger)
    matched = [
        ann
        for ann in announcements
        if any(kw in ann["subject"] for kw in TW_CONF_KEYWORDS)
    ]
    matched.sort(
        key=lambda x: (1 if x["code"] in TW_BLUE_CHIP_CODES else 0, x["published_at"]),
        reverse=True,
    )
    logger.info("台股法說會【軌道 A】篩選出 %d 筆法說會重訊公告。", len(matched))
    return matched[:20]


def extract_track_a_with_gemini(
    announcements: list[dict[str, str]],
) -> dict[int, Any]:
    if not announcements:
        return {}

    from google.genai import types

    _, BatchTwConferenceResponse = _build_calendar_schemas()
    client = get_gemini_client()
    today_ymd = now_tw().strftime("%Y-%m-%d")

    system_prompt = f"""你是台灣股市研究編輯，負責從上市櫃公司「法人說明會／業績發表會」公告內文，精準萃取出召開日期、時間與一句話市場觀察重點。

{COMPLIANCE_SYSTEM_RULE}

【萃取規則】
- 每個輸入公告都必須回傳對應相同 `index` 的結果。
- `conf_date`：請從內文找出法說會召開的**開始日期**，並換算為西元年 `YYYY-MM-DD`（民國年 + 1911 = 西元年；若無法辨識則使用今日 `{today_ymd}`）。
- `conf_time`：24 小時制 `HH:MM`，例如 `14:00`、`15:30`；若未註明時間則固定回傳 `14:30`。
- `tw_note`：一句話客觀說明本場法說會的觀察重點，嚴禁帶單。
"""

    payload = [
        {
            "index": idx,
            "code": ann["code"],
            "name": ann["name"],
            "market": ann["market"],
            "subject": ann["subject"],
            "description": ann["description"][:600],
        }
        for idx, ann in enumerate(announcements)
    ]

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=(
            f"請批次萃取以下 {len(payload)} 筆台股法說會公告的召開日期、時間與觀察重點：\n"
            + json.dumps(payload, ensure_ascii=False)
        ),
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=BatchTwConferenceResponse,
            temperature=0.1,
        ),
    )

    parsed = BatchTwConferenceResponse.model_validate_json(response.text)
    return {item.index: item for item in parsed.conferences}


def fetch_tw_conferences_track_b() -> list[dict[str, Any]]:
    current = now_tw()
    form_data = {
        "encodeURIComponent": "1",
        "step": "1",
        "firstin": "1",
        "off": "1",
        "TYPEK": "sii",
        "year": str(current.year - 1911),
        "month": f"{current.month:02d}",
    }

    try:
        resp = requests.post(
            MOPSOV_CONF_URL,
            data=form_data,
            headers={
                **DEFAULT_HEADERS,
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": "https://mopsov.twse.com.tw/mops/web/t100sb02_1",
            },
            timeout=12,
        )
        resp.raise_for_status()
        html_text = resp.text
    except requests.RequestException as exc:
        logger.warning(
            "台股法說會【軌道 B】MOPSOV 查詢失敗（無縫改依賴軌道 A）: %s", exc
        )
        return []

    results: list[dict[str, Any]] = []
    try:
        tr_blocks = re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, flags=re.S | re.I)
        for tr in tr_blocks:
            tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)
            if len(tds) < 4:
                continue
            cells = [
                html.unescape(re.sub(r"<[^>]+>", "", td)).strip() for td in tds
            ]
            code, name, raw_date = cells[0], cells[1], cells[2]
            raw_time = cells[3] if len(cells) > 3 else "14:30"
            if not re.match(r"^\d{4,6}$", code):
                continue

            start_date_token = raw_date.split("至")[0].strip().split()[0]
            iso_time = parse_roc_datetime(start_date_token, raw_time or "14:30")
            yyyymmdd = iso_time[:10].replace("-", "")
            results.append(
                {
                    "event_key": make_tw_conf_event_key(code, yyyymmdd),
                    "event_time": iso_time,
                    "country": "TW",
                    "title": f"{name} ({code}) 法人說明會",
                    "importance": 3 if code in TW_BLUE_CHIP_CODES else 2,
                    "previous_val": None,
                    "forecast_val": None,
                    "actual_val": None,
                    "impact_label": "pending",
                    "tw_note": f"關注 {name} ({code}.TW) 法說會揭露之最新營運數據、產能進度與產業展望說明。",
                }
            )
        logger.info("台股法說會【軌道 B】MOPSOV 解析成功：%d 場法說會。", len(results))
    except Exception as exc:
        logger.warning(
            "台股法說會【軌道 B】HTML 解析異常（無縫改依賴軌道 A）: %s", exc
        )
        return []

    return results


def build_tw_conference_rows(
    track_a_raw: list[dict[str, str]],
    track_b_rows: list[dict[str, Any]],
    *,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for row in track_b_rows:
        merged[row["event_key"]] = row

    ai_extracted: dict[int, Any] = {}
    if track_a_raw and not dry_run:
        try:
            logger.info(
                "台股法說會【軌道 A】將 %d 筆公告批次送交 %s 萃取日期與觀察重點...",
                len(track_a_raw),
                GEMINI_MODEL,
            )
            ai_extracted = extract_track_a_with_gemini(track_a_raw)
        except Exception as exc:
            logger.warning("Gemini 萃取法說會內文失敗，改用正則備援解析: %s", exc)

    for idx, ann in enumerate(track_a_raw):
        code, name = ann["code"], ann["name"]
        ai_item = ai_extracted.get(idx)

        if ai_item and re.match(r"^\d{4}-\d{2}-\d{2}$", ai_item.conf_date.strip()):
            conf_date = ai_item.conf_date.strip()
            conf_time = (
                ai_item.conf_time.strip()
                if re.match(r"^\d{1,2}:\d{2}$", ai_item.conf_time.strip())
                else "14:30"
            )
            tw_note = enforce_compliance_text(ai_item.tw_note.strip())
        else:
            conf_date, conf_time = extract_date_time_fallback(
                f"{ann['subject']} {ann['description']}",
                ann["published_at"],
            )
            tw_note = f"關注 {name} ({code}.TW) 法說會營運與產業展望說明（來源：{ann['market']} 重訊）。"

        event_time = parse_roc_datetime(conf_date, conf_time)
        yyyymmdd = event_time[:10].replace("-", "")
        event_key = make_tw_conf_event_key(code, yyyymmdd)

        merged[event_key] = {
            "event_key": event_key,
            "event_time": event_time,
            "country": "TW",
            "title": f"{name} ({code}) 法人說明會",
            "importance": 3 if code in TW_BLUE_CHIP_CODES else 2,
            "previous_val": None,
            "forecast_val": None,
            "actual_val": None,
            "impact_label": "pending",
            "tw_note": tw_note,
        }

    return list(merged.values())


# ============================================================================
# 4. 美股關鍵科技股財報（Nasdaq API 主力 + yfinance 備援 + 選配 Finnhub）
# ============================================================================
def fetch_nasdaq_earnings() -> tuple[dict[str, dict[str, Any]], int]:
    """
    主力來源：掃描昨日至未來 14 天 Nasdaq 公開 JSON API（每次請求 sleep 0.4 秒），
    僅保留 US_TECH_WATCHLIST 內的關鍵科技股財報。
    回傳 (rows_by_event_key, succeeded_days_count)
    """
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
    """
    備援機制：當 Nasdaq API 被擋或失敗時，針對核心 6 檔 (TSM, NVDA, AAPL, MU, AMD, AVGO)
    改用 yfinance.Ticker(sym).get_calendar()（不使用 get_earnings_dates()）補齊未來財報日期。
    """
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
            if isinstance(earn_dates, list) and earn_dates:
                dt_obj = earn_dates[0]
            else:
                dt_obj = earn_dates

            if dt_obj is None:
                continue

            if isinstance(dt_obj, datetime):
                us_date_ymd = dt_obj.strftime("%Y-%m-%d")
            elif isinstance(dt_obj, date):
                us_date_ymd = dt_obj.strftime("%Y-%m-%d")
            else:
                us_date_ymd = str(dt_obj)[:10]

            if not re.match(r"^\d{4}-\d{2}-\d{2}$", us_date_ymd):
                continue

            eps_avg = cal.get("Earnings Average")
            forecast_val = f"${float(eps_avg):.2f}" if eps_avg is not None else None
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
    """選配 Finnhub：若設定 FINNHUB_API_KEY，補上已公佈 EPS 實際值與客觀 impact_label"""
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
                "title": f"{meta['name']} ({sym}) 季度財報（{session}）" if session else f"{meta['name']} ({sym}) 季度財報",
                "importance": int(meta.get("importance", 3)),
                "previous_val": None,
                "forecast_val": est_str,
                "actual_val": actual_str,
                "impact_label": impact_label,
                "tw_note": meta["tw_note"],
            }
            updated += 1

    logger.info("美股財報【Finnhub 增強】已補齊／更新 %d 筆關鍵科技股財報數據。", updated)


def collect_us_tech_earnings_rows() -> list[dict[str, Any]]:
    rows_by_key, ok_days = fetch_nasdaq_earnings()
    if ok_days == 0:
        logger.warning("Nasdaq 財報 API 全數失敗或遭限流，啟動 yfinance 核心 6 檔備援...")
        rows_by_key = fetch_yfinance_earnings_fallback()
    enrich_earnings_with_finnhub(rows_by_key)
    return list(rows_by_key.values())


# ============================================================================
# Main Entrypoint
# ============================================================================
def main() -> int:
    parser = argparse.ArgumentParser(
        description="同步台美日總經日曆、央行利率決議、台股法說會與美股關鍵科技股財報至 Supabase"
    )
    parser.add_argument(
        "--scope",
        choices=["all", "macro", "earnings"],
        default="all",
        help="同步範圍：all（全部）、macro（總經／央行／台股法說）、earnings（美股科技股財報）",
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
    cbc_notice: dict[str, Any] = {}
    tw_track_a_raw: list[dict[str, str]] = []
    tw_track_b_rows: list[dict[str, Any]] = []
    earnings_rows: list[dict[str, Any]] = []

    if run_macro:
        ff_filtered = fetch_ff_calendar_raw()
        cbc_notice = detect_cbc_official_notices()
        tw_track_a_raw = fetch_tw_conferences_track_a()
        tw_track_b_rows = fetch_tw_conferences_track_b()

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
        cb_rows = load_central_bank_rows(ff_preview_by_key, cbc_notice) if run_macro else []
        tw_conf_rows = (
            build_tw_conference_rows(tw_track_a_raw, tw_track_b_rows, dry_run=True)
            if run_macro
            else []
        )

        print(f"\n=== [DRY-RUN] fetch_calendar.py (--scope {args.scope}) 抓取摘要 ===")
        if run_macro:
            print(f"1. ForexFactory (USD + JPY BOJ)：{len(ff_filtered)} 筆")
            print(f"2. 央行日程種子 (CBC + BOJ 未來90天)：{len(cb_rows)} 筆")
            for cb in cb_rows[:4]:
                print(
                    f"   - [{cb['event_key']}] {cb['event_time']} | {cb['country']} {cb['importance']}★ | {cb['title']}"
                )
            print(
                f"3. 台股法說會：軌道A={len(tw_track_a_raw)} / 軌道B={len(tw_track_b_rows)} / 合併去重={len(tw_conf_rows)} 筆"
            )
        if run_earnings:
            print(f"4. 美股關鍵科技股財報 (昨～未來14天)：{len(earnings_rows)} 筆")
            for er in earnings_rows[:5]:
                print(
                    f"   - [{er['event_key']}] {er['event_time']} | {er['importance']}★ | {er['title']} (預期: {er['forecast_val']})"
                )
        return 0

    supabase = get_supabase_client()
    merged_by_key: dict[str, dict[str, Any]] = {}

    if run_macro:
        ff_rows = build_ff_event_rows(supabase, ff_filtered)
        ff_by_key = {row["event_key"]: row for row in ff_rows}
        for row in ff_rows:
            merged_by_key[row["event_key"]] = row

        # 央行靜態日程覆蓋／合併 BOJ 與 CBC（保留 ForexFactory 前值／預期／公佈值）
        cb_rows = load_central_bank_rows(ff_by_key, cbc_notice)
        for row in cb_rows:
            merged_by_key[row["event_key"]] = row

        tw_conf_rows = build_tw_conference_rows(
            tw_track_a_raw, tw_track_b_rows, dry_run=False
        )
        for row in tw_conf_rows:
            merged_by_key[row["event_key"]] = row

    if run_earnings:
        for row in earnings_rows:
            merged_by_key[row["event_key"]] = row

    all_rows = list(merged_by_key.values())
    if not all_rows:
        logger.info("本次無可寫入之財經日曆事件。")
        return 0

    # 分批 upsert 避免單次 payload 過大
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
