#!/usr/bin/env python3
"""
台股版金十數據 (TW-Jin10) — 台美財經日曆同步腳本（美國總經 + 台股法說會雙軌抓取）
1. 美國總經日曆：抓取 ForexFactory 免費週曆 JSON，篩選 USD High/Medium，僅對新事件或新公佈值呼叫 Gemini
2. 台股法說會雙軌抓取：
   - 軌道 A（主力）：從上市 (TWSE t187ap04_L) + 上櫃 (TPEx mopsfin_t187ap04_O) 篩選法說會／業績發表會公告，
     批次交由 Gemini 萃取確切召開日期、時間與一句話觀察重點 (tw_note)
   - 軌道 B（備援增強）：向 https://mopsov.twse.com.tw/mops/web/ajax_t100sb02_1 查詢當月法說會（timeout=12s），
     若遇海外 IP 限流或格式變更僅記錄 warning，無縫依賴軌道 A
3. 統一寫入 Supabase economic_events（台股法說會 event_key = tw_conf_{code}_{YYYYMMDD} 避免雙軌重複）
4. 支援 --dry-run 參數進行本機抓取與解析測試（不呼叫 Gemini、不寫入 Supabase）
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import (
    COMPLIANCE_SYSTEM_RULE,
    DEFAULT_HEADERS,
    GEMINI_MODEL,
    TW_BLUE_CHIP_CODES,
    TW_TZ,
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
IMPACT_TO_STARS = {"High": 3, "Medium": 2}
TW_CONF_KEYWORDS = ("法人說明會", "法說會", "業績發表會")


def _build_calendar_schemas():
    from pydantic import BaseModel, Field

    class EnrichedCalendarEvent(BaseModel):
        event_key: str = Field(description="對應輸入的 event_key，不可更改")
        title: str = Field(
            description="台灣慣用繁體中文財經事件名稱，例如「美國 11 月核心 CPI 年增率」"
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


def make_us_event_key(date_ymd: str, raw_title: str) -> str:
    digest = hashlib.sha256(
        f"{date_ymd}|{raw_title.strip().lower()}".encode("utf-8")
    ).hexdigest()[:12]
    return f"{date_ymd}-us-{digest}"


def make_tw_conf_event_key(code: str, yyyymmdd: str) -> str:
    return f"tw_conf_{code.strip()}_{yyyymmdd}"


def parse_ff_datetime(raw_date: str) -> tuple[str, str]:
    """將 ForexFactory ISO 時間轉為台灣時區 (UTC+8) ISO 字串與 YYYY-MM-DD 日期鍵"""
    dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
    dt_tw = dt.astimezone(TW_TZ)
    return dt_tw.isoformat(timespec="seconds"), dt_tw.strftime("%Y-%m-%d")


def clean_val(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def extract_date_time_fallback(text: str, fallback_iso: str) -> tuple[str, str]:
    """
    從法說會公告內文以正則萃取召開日期與時間（供 --dry-run 或 Gemini 遺漏時備援）：
    回傳 (YYYY-MM-DD, HH:MM)
    """
    conf_date: str | None = None
    conf_time = "14:30"

    # 民國年格式：115年12月20日 或 115/12/20
    m_roc = re.search(r"(1\d{2})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})", text)
    if m_roc:
        y = int(m_roc.group(1)) + 1911
        mo = int(m_roc.group(2))
        d = int(m_roc.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            conf_date = f"{y:04d}-{mo:02d}-{d:02d}"

    # 西元年格式：2026年12月20日 或 2026/12/20
    if not conf_date:
        m_ad = re.search(r"(20\d{2})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})", text)
        if m_ad:
            y, mo, d = int(m_ad.group(1)), int(m_ad.group(2)), int(m_ad.group(3))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                conf_date = f"{y:04d}-{mo:02d}-{d:02d}"

    # 萃取時間：14:30 或 14時30分
    m_time = re.search(r"(\d{1,2})\s*[:：時]\s*(\d{2})", text)
    if m_time:
        hh, mm = int(m_time.group(1)), int(m_time.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            conf_time = f"{hh:02d}:{mm:02d}"

    if not conf_date:
        conf_date = fallback_iso[:10]

    return conf_date, conf_time


# ============================================================================
# 1. 美國 ForexFactory 總經日曆
# ============================================================================
def fetch_us_calendar_raw() -> list[dict[str, Any]]:
    logger.info("開始抓取 ForexFactory 本週財經日曆 JSON...")
    resp = safe_http_get(FOREX_FACTORY_URL, logger=logger)
    if resp is None:
        logger.warning("ForexFactory 日曆來源暫時無法存取，略過美國總經更新。")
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

    for ev in raw_events:
        if str(ev.get("country", "")).upper() != "USD":
            continue
        impact = str(ev.get("impact", "")).strip()
        if impact not in IMPACT_TO_STARS:
            continue

        raw_title = str(ev.get("title", "")).strip()
        raw_date = str(ev.get("date", "")).strip()
        if not raw_title or not raw_date:
            continue

        try:
            event_time_tw, date_ymd = parse_ff_datetime(raw_date)
        except Exception:
            continue

        event_key = make_us_event_key(date_ymd, raw_title)
        if event_key in seen_keys:
            continue
        seen_keys.add(event_key)

        filtered.append(
            {
                "event_key": event_key,
                "event_time": event_time_tw,
                "country": "US",
                "raw_title": raw_title,
                "importance": IMPACT_TO_STARS[impact],
                "previous_val": clean_val(ev.get("previous")),
                "forecast_val": clean_val(ev.get("forecast")),
                "actual_val": clean_val(ev.get("actual")),
            }
        )

    logger.info("ForexFactory 篩選出 %d 筆美國 High/Medium 重點日曆事件。", len(filtered))
    return filtered


def enrich_us_events_with_gemini(
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    from google.genai import types

    BatchCalendarResponse, _ = _build_calendar_schemas()
    client = get_gemini_client()
    system_prompt = f"""你是台灣專業總經與美台股市分析編輯，負責將美國財經日曆事件翻譯為台灣投資人慣用的繁體中文財經術語，並提供客觀的台股連動解讀。

{COMPLIANCE_SYSTEM_RULE}

【翻譯與判定規則】
- 每個輸入事件都必須輸出對應相同 `event_key` 的結果。
- `title`：翻譯為台灣財經新聞常用名稱（例如 CPI、核心 PCE、非農就業、初領失業救濟金人數、ISM 製造業 PMI、FOMC 利率決議）。
- `impact_label` 判定：
  - 若 `actual_val` 為 `null`（尚未公佈），`impact_label` **必須**為 `pending`。
  - 若 `actual_val` 已有數值：依據數據與 `forecast_val` 差異，客觀評估對美債殖利率、費城半導體與台股風險偏好的歷史連動方向（`bullish_tw` 利多台股、`bearish_tw` 利空台股、`neutral` 符合預期或影響中性）。
"""
    user_prompt = (
        f"請批次處理以下 {len(items)} 筆美國財經日曆事件：\n"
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


def build_us_event_rows(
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
            "美國日曆共有 %d 筆新事件或剛公佈數值，批次送交 %s 翻譯與解讀...",
            len(need_gemini),
            GEMINI_MODEL,
        )
        enriched_map = enrich_us_events_with_gemini(need_gemini)
    else:
        logger.info("美國日曆無新事件或新公佈值，略過 Gemini 呼叫。")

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
                "country": "US",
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
# 2. 台股法說會雙軌抓取（軌道 A：上市櫃 OpenAPI 重訊 + 軌道 B：MOPSOV 備援）
# ============================================================================
def fetch_tw_conferences_track_a() -> list[dict[str, str]]:
    """軌道 A（主力）：從上市 TWSE + 上櫃 TPEx OpenAPI 篩選法說會／業績發表會公告"""
    announcements, _ = fetch_tw_mops_announcements(logger)
    matched = [
        ann
        for ann in announcements
        if any(kw in ann["subject"] for kw in TW_CONF_KEYWORDS)
    ]
    # 權值股優先排序，最多取 20 場避免過度消耗單次 Token
    matched.sort(
        key=lambda x: (1 if x["code"] in TW_BLUE_CHIP_CODES else 0, x["published_at"]),
        reverse=True,
    )
    logger.info("台股法說會【軌道 A】篩選出 %d 筆法說會重訊公告。", len(matched))
    return matched[:20]


def extract_track_a_with_gemini(
    announcements: list[dict[str, str]],
) -> dict[int, Any]:
    """批次呼叫 Gemini 從法說會公告內文萃取確切日期、時間與一句話觀察重點"""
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
- `conf_date`：請從內文找出法說會召開的**開始日期**，並換算為西元年 `YYYY-MM-DD`（注意：民國年 + 1911 = 西元年，例如民國 115 年為 2026 年；若內文無法辨識則使用今日 `{today_ymd}`）。
- `conf_time`：24 小時制 `HH:MM`，例如 `14:00`、`15:30`；若內文未註明時間則固定回傳 `14:30`。
- `tw_note`：一句話客觀說明本場法說會的觀察重點（例如公司營運概況、法說主辦機構或所屬產業展望焦點），嚴禁帶單。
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

    user_prompt = (
        f"請批次萃取以下 {len(payload)} 筆台股法說會公告的召開日期、時間與觀察重點：\n"
        + json.dumps(payload, ensure_ascii=False)
    )

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=user_prompt,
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
    """
    軌道 B（備援增強）：查詢 MOPSOV 當月法說會一覽表 (timeout=12s)
    若因海外 IP 限流、連線逾時或 HTML 格式變動失敗，僅記錄 warning 並回傳空陣列，無縫依賴軌道 A。
    """
    current = now_tw()
    roc_year = str(current.year - 1911)
    month_str = f"{current.month:02d}"

    form_data = {
        "encodeURIComponent": "1",
        "step": "1",
        "firstin": "1",
        "off": "1",
        "TYPEK": "sii",
        "year": roc_year,
        "month": month_str,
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

    # 輕量解析 HTML 表格列，擷取 (公司代號, 公司名稱, 日期, 時間)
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
            code = cells[0]
            name = cells[1]
            raw_date = cells[2]
            raw_time = cells[3] if len(cells) > 3 else "14:30"

            if not re.match(r"^\d{4,6}$", code):
                continue

            # 日期可能為範圍 "115/12/18 至 115/12/18"，取起始日期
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

    # 先放入軌道 B（備援），若軌道 A 有同場法說會則以軌道 A（含 Gemini 觀察重點）覆蓋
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
        code = ann["code"]
        name = ann["name"]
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


def main() -> int:
    parser = argparse.ArgumentParser(
        description="同步美國 ForexFactory 總經日曆與台股法說會（雙軌抓取）至 Supabase"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="僅執行本機抓取與解析測試（不呼叫 Gemini、不寫入 Supabase）",
    )
    args = parser.parse_args()

    us_filtered = fetch_us_calendar_raw()
    tw_track_a_raw = fetch_tw_conferences_track_a()
    tw_track_b_rows = fetch_tw_conferences_track_b()

    if args.dry_run:
        tw_rows = build_tw_conference_rows(
            tw_track_a_raw, tw_track_b_rows, dry_run=True
        )
        print("\n=== [DRY-RUN] fetch_calendar.py 台美日曆與法說會抓取摘要 ===")
        print(f"美國 ForexFactory 重點事件：{len(us_filtered)} 筆")
        print(
            f"台股法說會：軌道 A (TWSE/TPEx) = {len(tw_track_a_raw)} 筆 | 軌道 B (MOPSOV) = {len(tw_track_b_rows)} 筆 | 合併去重後 = {len(tw_rows)} 筆"
        )
        for sample in tw_rows[:5]:
            print(
                f"  - [{sample['event_key']}] {sample['event_time']} | {sample['importance']}★ | {sample['title']}"
            )
        return 0

    supabase = get_supabase_client()
    us_rows = build_us_event_rows(supabase, us_filtered)
    tw_rows = build_tw_conference_rows(
        tw_track_a_raw, tw_track_b_rows, dry_run=False
    )

    all_rows = us_rows + tw_rows
    if not all_rows:
        logger.info("本次無可寫入之台美財經日曆事件。")
        return 0

    supabase.table("economic_events").upsert(
        all_rows, on_conflict="event_key"
    ).execute()
    logger.info(
        "已成功 upsert %d 筆財經日曆事件至 Supabase economic_events（美國 %d 筆、台股法說會 %d 筆）。",
        len(all_rows),
        len(us_rows),
        len(tw_rows),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
