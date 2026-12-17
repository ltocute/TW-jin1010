#!/usr/bin/env python3
"""
台股版金十數據 (TW-Jin10) — 四大情報層即時快訊抓取與 Gemini 批次改寫管線
四大情報層：
  1. 政府政策層（行政院、行政院院會、經濟部、財經部會 Google News RSS，經 GOV_INDUSTRY_KEYWORDS 預過濾）
  2. 台灣財經媒體層（財訊、鉅亨網、中央社、經濟日報／工商時報／科技新報精選）
  3. 國際連動層（CNBC Finance/Tech、Google News 國際半導體與聯準會英文快訊）
  4. 官方重訊與處置層（TWSE/TPEx 上市櫃兩段式降噪重訊 + TWSE 當日處置股公告摘要）

防呆與額度控管：
  - 單源隔離（timeout=10s，任一來源失敗僅記 WARNING 不中斷）
  - 來源配額輪流取樣（單次最多 20 則未入庫候選，避免單一高頻媒體洗版）
  - Gemini 跨來源語意去重（撈取過去 4 小時最新 25 則已發佈標題作為 existing_titles，重複事件標記 skip=True 濾除）
  - 嚴格遵守台灣《證券投資信託及顧問法》與著作權合規（僅依標題摘要客觀重組，嚴禁全文照抄或帶單）
  - 支援 --dry-run 參數進行本機各來源抓取與預過濾筆數驗證
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import html
import json
import re
import sys
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Optional

try:
    import feedparser
except ImportError:
    feedparser = None  # type: ignore[assignment]

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import (
    COMPLIANCE_SYSTEM_RULE,
    GEMINI_MODEL,
    GOV_INDUSTRY_KEYWORDS,
    NEWS_SOURCES,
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
    slugify_ascii,
)

logger = configure_logging("fetch_news")

MAX_ITEMS_PER_RUN = 20
TWSE_PUNISH_URL = "https://www.twse.com.tw/rwd/zh/announcement/punish?response=json"

# 第一段降噪：排除例行行政雜訊黑名單主旨
MOPS_BLACKLIST_KEYWORDS: tuple[str, ...] = (
    "背書保證",
    "資金貸與",
    "董事會召開",
    "召開董事會",
    "董事會日期",
    "稽核主管",
    "會計主管",
    "財務主管",
    "公司治理主管",
    "發言人異動",
    "代理發言人",
    "股東會紀念品",
    "變更股務代理",
)

# 第二段保留：高波動／重大營運關鍵字
MOPS_HIGH_IMPACT_KEYWORDS: tuple[str, ...] = (
    "自結",
    "財報",
    "EPS",
    "股利",
    "配息",
    "併購",
    "庫藏股",
    "減資",
    "增資",
    "擴廠",
    "資本支出",
    "處置",
    "暫停交易",
    "澄清媒體",
)


@dataclass
class RawNewsItem:
    hash_id: str
    title: str
    summary: str
    source_name: str
    source_url: str
    published_at: str
    hint_category: str
    layer: str
    stock_code: str | None = None
    market: str | None = None
    forced_importance: int | None = None
    forced_tags: tuple[str, ...] = ()


@dataclass
class SourceStat:
    layer: str
    name: str
    raw_count: int
    kept_count: int
    status: str = "ok"


def _build_news_schemas():
    from pydantic import BaseModel, Field

    class RewrittenNewsItem(BaseModel):
        index: int = Field(description="對應輸入清單中的原始 index 編號")
        skip: bool = Field(
            default=False,
            description="若與 existing_titles 或同批次較前面條目為同一事件且無實質新數據，請設為 true 跳過不寫入",
        )
        title: str = Field(description="繁體中文精簡快訊標題（35字以內）")
        content: str = Field(
            description="1~3句金十風格高密度財經快訊本體（嚴禁全文照抄，須客觀重組事實）"
        )
        tw_impact: str = Field(
            description="一句話白話說明對台股族群、權值股或受惠／受影響產業的客觀連動（嚴禁帶單）"
        )
        importance: int = Field(
            ge=1,
            le=5,
            description="1~5整數；美股權值暴漲暴跌、聯準會、台積電或重大政策才給4~5",
        )
        sentiment: Literal["bullish", "bearish", "neutral"] = Field(
            description="對台股相關族群或大盤之客觀方向：bullish / bearish / neutral"
        )
        tags: list[str] = Field(
            default_factory=list,
            description="2~5個標準化台股4碼代號或關鍵字陣列，例如 ['2330', '費半', 'AI伺服器']",
        )
        category: Literal["us_market", "tw_stock", "macro", "mops", "industry"] = Field(
            description="分類：us_market / tw_stock / macro / mops / industry（政府政策新聞歸類為 macro）"
        )
        source_name: Optional[str] = Field(
            default=None,
            description="精簡來源名稱，例如 財訊、行政院、經濟部、鉅亨網、中央社、證交所",
        )
        slug: Optional[str] = Field(
            default=None,
            description="僅 skip=false 且 importance >= 4 時產出英文 SEO slug（格式 YYYY-MM-DD-short-keyword），其餘一律回傳 null",
        )

    class BatchNewsResponse(BaseModel):
        items: list[RewrittenNewsItem]

    BatchNewsResponse.model_rebuild(
        _types_namespace={"RewrittenNewsItem": RewrittenNewsItem}
    )
    return BatchNewsResponse


def make_hash_id(source_url: str, title: str) -> str:
    raw = f"{source_url.strip()}{title.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def strip_html(text: str) -> str:
    cleaned = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", cleaned).strip()


def matches_gov_keywords(text: str) -> bool:
    lowered = text.lower()
    return any(kw.lower() in lowered for kw in GOV_INDUSTRY_KEYWORDS)


def parse_rss_published(entry: dict) -> str:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        try:
            ts = calendar.timegm(parsed)
            return (
                datetime.fromtimestamp(ts, tz=timezone.utc)
                .astimezone(TW_TZ)
                .isoformat(timespec="seconds")
            )
        except Exception:
            pass
    return now_tw().isoformat(timespec="seconds")


def fetch_rss_layers() -> tuple[list[RawNewsItem], list[SourceStat]]:
    """抓取政府政策層、台灣財經媒體層與國際連動層所有 RSS（單源隔離防呆）"""
    stats: list[SourceStat] = []
    if feedparser is None:
        logger.warning(
            "未安裝 feedparser，略過 RSS 抓取（請執行 pip install -r scripts/requirements.txt）。"
        )
        for src in NEWS_SOURCES:
            stats.append(SourceStat(src["layer"], src["name"], 0, 0, "no_feedparser"))
        return [], stats

    items: list[RawNewsItem] = []
    last_was_google_news = False
    for src in NEWS_SOURCES:
        name = str(src["name"])
        layer = str(src["layer"])
        require_gov_filter = bool(src.get("require_gov_filter", False))
        max_entries = int(src.get("max_entries", 10))
        is_google_news = "news.google.com" in str(src["url"])
        if is_google_news and last_was_google_news:
            time.sleep(1.5)
        last_was_google_news = is_google_news

        resp = safe_http_get(src["url"], logger=logger, timeout=10)
        if resp is None:
            stats.append(SourceStat(layer, name, 0, 0, "http_error"))
            continue

        try:
            feed = feedparser.parse(resp.content)
            entries = (feed.entries or [])[:max_entries]
            raw_count = len(entries)
            kept_count = 0

            for entry in entries:
                title = strip_html(str(entry.get("title", "")))
                link = str(entry.get("link", "")).strip()
                summary = strip_html(
                    str(entry.get("summary") or entry.get("description") or "")
                )
                if not title or not link:
                    continue

                if require_gov_filter and not matches_gov_keywords(
                    f"{title} {summary}"
                ):
                    continue

                forced_tags: tuple[str, ...] = (
                    ("政策", name) if require_gov_filter else ()
                )

                items.append(
                    RawNewsItem(
                        hash_id=make_hash_id(link, title),
                        title=title,
                        summary=summary[:400],
                        source_name=name,
                        source_url=link,
                        published_at=parse_rss_published(entry),
                        hint_category=str(src["hint_category"]),
                        layer=layer,
                        forced_tags=forced_tags,
                    )
                )
                kept_count += 1

            stats.append(SourceStat(layer, name, raw_count, kept_count, "ok"))
            logger.info(
                "RSS [%s/%s] 抓取=%d、預過濾保留=%d",
                layer,
                name,
                raw_count,
                kept_count,
            )
        except Exception as exc:
            logger.warning("解析 RSS 失敗 [%s]（略過不中斷）: %s", name, exc)
            stats.append(SourceStat(layer, name, 0, 0, "parse_error"))

    return items, stats


def fetch_mops_items() -> tuple[list[RawNewsItem], list[SourceStat]]:
    """上市 (TWSE) + 上櫃 (TPEx) 重大訊息兩段式降噪過濾"""
    announcements, raw_counts = fetch_tw_mops_announcements(logger)
    scored: list[tuple[int, dict[str, str]]] = []
    kept_by_market = {"TWSE": 0, "TPEx": 0}

    for ann in announcements:
        subject = ann["subject"]
        code = ann["code"]

        if any(bad in subject for bad in MOPS_BLACKLIST_KEYWORDS):
            continue

        is_blue_chip = code in TW_BLUE_CHIP_CODES
        hit_high_impact = any(
            kw.lower() in subject.lower() for kw in MOPS_HIGH_IMPACT_KEYWORDS
        )
        if not (is_blue_chip or hit_high_impact):
            continue

        score = (10 if is_blue_chip else 0) + (5 if hit_high_impact else 0)
        scored.append((score, ann))
        kept_by_market[ann["market"]] += 1

    scored.sort(key=lambda x: (x[0], x[1]["published_at"]), reverse=True)

    items: list[RawNewsItem] = []
    for _, ann in scored[:12]:
        code = ann["code"]
        name = ann["name"]
        market = ann["market"]
        source_name = "證交所" if market == "TWSE" else "櫃買中心"
        market_label = "上市重訊" if market == "TWSE" else "上櫃重訊"
        title = f"【{market_label}】{name} ({code}.TW) {ann['subject']}"
        source_url = (
            f"https://mops.twse.com.tw/mops/web/t05st01"
            f"?co_id={code}&date={ann['raw_date']}&seq={ann['seq']}&mkt={market}"
        )
        items.append(
            RawNewsItem(
                hash_id=make_hash_id(source_url, title),
                title=title,
                summary=ann["description"][:400],
                source_name=source_name,
                source_url=source_url,
                published_at=ann["published_at"],
                hint_category="mops",
                layer="官方重訊與處置",
                stock_code=code,
                market=market,
            )
        )

    stats = [
        SourceStat("官方重訊與處置", "上市重訊 (TWSE)", raw_counts["TWSE"], kept_by_market["TWSE"]),
        SourceStat("官方重訊與處置", "上櫃重訊 (TPEx)", raw_counts["TPEx"], kept_by_market["TPEx"]),
    ]
    return items, stats


def fetch_twse_punish_item() -> tuple[list[RawNewsItem], SourceStat]:
    """每日處置股自動轉快訊（可降級）：僅抓取今日最新公告之處置股組裝為 1 則摘要"""
    resp = safe_http_get(TWSE_PUNISH_URL, logger=logger, timeout=10)
    if resp is None:
        return [], SourceStat("官方重訊與處置", "證交所處置股", 0, 0, "http_error")

    try:
        payload = resp.json()
        rows = payload.get("data") or []
    except Exception as exc:
        logger.warning("解析 TWSE 處置股 JSON 失敗（略過）: %s", exc)
        return [], SourceStat("官方重訊與處置", "證交所處置股", 0, 0, "parse_error")

    today_ymd = now_tw().strftime("%Y-%m-%d")
    today_stocks: list[tuple[str, str, str]] = []
    seen_codes: set[str] = set()

    for row in rows:
        if not isinstance(row, list) or len(row) < 7:
            continue
        pub_date_raw = str(row[1]).strip()
        code = str(row[2]).strip()
        name = str(row[3]).strip()
        period = str(row[6]).strip()
        pub_iso = parse_roc_datetime(pub_date_raw, "180000")
        if pub_iso[:10] != today_ymd or not code or code in seen_codes:
            continue
        seen_codes.add(code)
        today_stocks.append((code, name, period))

    if not today_stocks:
        logger.info("TWSE 處置股檢查完成：總筆數=%d，今日新公告=0 檔。", len(rows))
        return [], SourceStat("官方重訊與處置", "證交所處置股", len(rows), 0, "ok")

    stock_labels = [f"{name} ({code}.TW)" for code, name, _ in today_stocks[:10]]
    codes = [code for code, _, _ in today_stocks[:5]]
    summary_lines = [
        f"{name}({code}) 處置期間 {period}" for code, name, period in today_stocks[:10]
    ]
    title = f"證交所今日公告 {len(today_stocks)} 檔處置股：{'、'.join(stock_labels[:4])}"
    if len(today_stocks) > 4:
        title += f" 等 {len(today_stocks)} 檔"

    item = RawNewsItem(
        hash_id=make_hash_id(f"twse-punish-{today_ymd}", ",".join(sorted(seen_codes))),
        title=title,
        summary="證交所今日最新處置有價證券清單：" + "；".join(summary_lines),
        source_name="證交所",
        source_url="https://www.twse.com.tw/zh/announcement/punish.html",
        published_at=now_tw().isoformat(timespec="seconds"),
        hint_category="tw_stock",
        layer="官方重訊與處置",
        forced_importance=3,
        forced_tags=("處置股", *codes),
    )
    logger.info("TWSE 處置股檢查完成：今日新公告 %d 檔，已組裝為 1 則摘要快訊。", len(today_stocks))
    return [item], SourceStat("官方重訊與處置", "證交所處置股", len(rows), 1, "ok")


def select_balanced_candidates(
    candidates: list[RawNewsItem],
    *,
    existing_hashes: set[str],
    limit: int = MAX_ITEMS_PER_RUN,
) -> list[RawNewsItem]:
    """
    依 hash_id 去重後，按來源分桶並以「輪流取樣 (Round-Robin)」選出最多 limit 則，
    確保政府政策、財訊、台灣主流財經媒體、官方重訊／處置股與國際半導體新聞都能均衡曝光。
    """
    unique_items: list[RawNewsItem] = []
    seen_hashes: set[str] = set()
    for item in candidates:
        if item.hash_id in existing_hashes or item.hash_id in seen_hashes:
            continue
        seen_hashes.add(item.hash_id)
        unique_items.append(item)

    # 依來源分桶，每桶內依發佈時間由新到舊排序
    buckets: OrderedDict[str, list[RawNewsItem]] = OrderedDict()
    for item in unique_items:
        buckets.setdefault(item.source_name, []).append(item)
    for bucket in buckets.values():
        bucket.sort(key=lambda x: x.published_at, reverse=True)

    selected: list[RawNewsItem] = []
    while len(selected) < limit and buckets:
        empty_keys: list[str] = []
        for src_name, bucket in buckets.items():
            if len(selected) >= limit:
                break
            if bucket:
                selected.append(bucket.pop(0))
            if not bucket:
                empty_keys.append(src_name)
        for k in empty_keys:
            buckets.pop(k, None)

    selected.sort(key=lambda x: x.published_at, reverse=True)
    return selected


def fetch_existing_hashes_and_recent_titles(
    supabase, candidates: list[RawNewsItem]
) -> tuple[set[str], list[str]]:
    """一次查詢已存在 hash_id 與過去 4 小時最新 25 則已發佈標題（供 Gemini 跨來源去重）"""
    all_hashes = list({item.hash_id for item in candidates})
    existing_hashes: set[str] = set()

    for start in range(0, len(all_hashes), 50):
        chunk = all_hashes[start : start + 50]
        res = (
            supabase.table("flash_news")
            .select("hash_id")
            .in_("hash_id", chunk)
            .execute()
        )
        for row in res.data or []:
            if row.get("hash_id"):
                existing_hashes.add(str(row["hash_id"]))

    since_4h = (now_tw() - timedelta(hours=4)).isoformat(timespec="seconds")
    recent_res = (
        supabase.table("flash_news")
        .select("title")
        .gte("published_at", since_4h)
        .order("published_at", desc=True)
        .limit(25)
        .execute()
    )
    recent_titles = [
        str(r["title"]).strip() for r in (recent_res.data or []) if r.get("title")
    ]
    return existing_hashes, recent_titles


def rewrite_batch_with_gemini(
    items: list[RawNewsItem], existing_titles: list[str]
) -> list[Any]:
    """單次 Batch Prompt 呼叫 Gemini（含跨來源去重 skip=true 與著作權／合規護欄）"""
    from google.genai import types

    BatchNewsResponse = _build_news_schemas()
    client = get_gemini_client()
    today_str = now_tw().strftime("%Y-%m-%d")

    system_prompt = f"""你是台灣專業財經快訊終端「台股戰情 TW-Jin10」的資深編輯，負責將政府政策、上市櫃重訊、台灣財經媒體與國際半導體新聞改寫為金十數據風格的極速快訊，並補上客觀台股連動解讀。

{COMPLIANCE_SYSTEM_RULE}

【跨來源語意去重規則 — 極重要】
1. 輸入資料包含 `existing_titles`（過去 4 小時網站已發佈的標題清單）與本次 `candidates`。
2. 若某則候選新聞與 `existing_titles` 中的任一標題、或與同批次前面（較小 `index`）的候選新聞報導的是**同一事件且沒有實質新數據**，請務必將該則標記為 `"skip": true`（系統會自動過濾不寫入），徹底避免多媒體重複洗版。

【著作權與改寫規範】
1. 僅根據標題與摘要進行客觀資訊重組，輸出 1~3 句金十風格高密度快訊，**嚴禁全文照抄**原文句子。
2. 行政院、經濟部及財經部會政策新聞：`category` 歸類為 `macro`，且 `tw_impact` 必須明確點出受惠或受影響的台股產業族群（例如半導體、重電、綠能、儲能、軍工、生技、航運、金融、營建等），嚴禁出現任何個股買賣建議。
3. `source_name` 請保留簡潔來源名稱（如「財訊」「行政院」「經濟部」「鉅亨網」「中央社」「證交所」「櫃買中心」「CNBC」）。
4. `importance`（1~5 整數）：僅美股權值劇烈波動、聯準會／央行決策、台積電重大消息或重大產業政策給 4~5 星；僅 `skip=false` 且 `importance >= 4` 才產出英文 SEO `slug`（格式 `{today_str}-short-keyword`），其餘一律回傳 `null`。
5. `tags`：2~5 個精準標籤，若涉及台股個股請放入 4 碼純數字代號（如 `2330`、`2317`），並可搭配族群詞或政策標籤。
"""

    payload = {
        "existing_titles": existing_titles,
        "candidates": [
            {
                "index": idx,
                "layer": item.layer,
                "source_name": item.source_name,
                "hint_category": item.hint_category,
                "stock_code": item.stock_code,
                "published_at": item.published_at,
                "title": item.title,
                "summary": item.summary,
            }
            for idx, item in enumerate(items)
        ],
    }

    user_prompt = (
        f"請依據 existing_titles 進行跨來源去重，並將以下 {len(items)} 則候選新聞批次改寫為金十風格快訊 JSON：\n"
        + json.dumps(payload, ensure_ascii=False)
    )

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=user_prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=BatchNewsResponse,
            temperature=0.2,
        ),
    )

    parsed = BatchNewsResponse.model_validate_json(response.text)
    return parsed.items


def main() -> int:
    parser = argparse.ArgumentParser(
        description="抓取四大情報層（政府政策、台灣財經媒體、國際連動、官方重訊與處置股）並批次改寫寫入 Supabase"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="本機測試各來源抓取筆數、預過濾結果與輪流配額挑選（不呼叫 Gemini、不寫入 Supabase）",
    )
    args = parser.parse_args()

    logger.info("開始執行四大情報層即時快訊抓取...")
    rss_items, rss_stats = fetch_rss_layers()
    mops_items, mops_stats = fetch_mops_items()
    punish_items, punish_stat = fetch_twse_punish_item()

    all_stats = rss_stats + mops_stats + [punish_stat]
    all_candidates = mops_items + punish_items + rss_items

    if args.dry_run:
        balanced = select_balanced_candidates(
            all_candidates, existing_hashes=set(), limit=MAX_ITEMS_PER_RUN
        )
        print("\n=== [DRY-RUN] fetch_news.py 四大情報層各來源抓取與預過濾統計 ===")
        print(f"{'情報層':<10} | {'來源名稱':<16} | {'原始抓取':>6} | {'預過濾保留':>8} | 狀態")
        print("-" * 64)
        for st in all_stats:
            print(
                f"{st.layer:<10} | {st.name:<16} | {st.raw_count:>6} | {st.kept_count:>8} | {st.status}"
            )
        print("-" * 64)
        print(
            f"合計預過濾候選：{len(all_candidates)} 則 -> 來源輪流配額平衡後選出：{len(balanced)} 則（上限 {MAX_ITEMS_PER_RUN} 則）"
        )
        for idx, item in enumerate(balanced, start=1):
            print(
                f"  {idx:02d}. [{item.layer}/{item.source_name}] {item.published_at[11:16]} | {item.title[:65]}"
            )
        return 0

    supabase = get_supabase_client()
    existing_hashes, recent_titles = fetch_existing_hashes_and_recent_titles(
        supabase, all_candidates
    )
    unprocessed = select_balanced_candidates(
        all_candidates, existing_hashes=existing_hashes, limit=MAX_ITEMS_PER_RUN
    )

    if not unprocessed:
        logger.info("無未處理的新快訊，結束執行（0 次 Gemini 呼叫）。")
        return 0

    logger.info(
        "輪流配額選出 %d 則未處理新快訊（附帶過去 4 小時 %d 則已發佈標題做跨來源去重），送交 %s 改寫...",
        len(unprocessed),
        len(recent_titles),
        GEMINI_MODEL,
    )
    rewritten_items = rewrite_batch_with_gemini(unprocessed, recent_titles)

    today_str = now_tw().strftime("%Y-%m-%d")
    rows_to_insert: list[dict[str, Any]] = []
    used_slugs: set[str] = set()
    skipped_dupes = 0

    for rw in rewritten_items:
        if rw.index < 0 or rw.index >= len(unprocessed):
            continue
        if rw.skip:
            skipped_dupes += 1
            continue

        raw = unprocessed[rw.index]
        importance = (
            raw.forced_importance
            if raw.forced_importance is not None
            else max(1, min(5, int(rw.importance)))
        )

        slug_value: str | None = None
        if importance >= 4:
            candidate_slug = slugify_ascii(
                rw.slug or "",
                date_prefix=today_str,
                fallback_suffix=raw.hash_id,
            )
            if candidate_slug in used_slugs:
                candidate_slug = f"{candidate_slug}-{raw.hash_id[:6]}"
            used_slugs.add(candidate_slug)
            slug_value = candidate_slug

        clean_tags = [str(t).strip() for t in rw.tags if str(t).strip()]
        for ft in raw.forced_tags:
            if ft and ft not in clean_tags:
                clean_tags.insert(0, ft)
        if raw.stock_code and raw.stock_code not in clean_tags:
            clean_tags.insert(0, raw.stock_code)
        clean_tags = clean_tags[:6]

        final_category = "mops" if raw.hint_category == "mops" else rw.category
        if raw.layer == "政府政策":
            final_category = "macro"

        final_source = (rw.source_name or raw.source_name).strip() or raw.source_name

        rows_to_insert.append(
            {
                "hash_id": raw.hash_id,
                "published_at": raw.published_at,
                "title": enforce_compliance_text(rw.title.strip()),
                "content": enforce_compliance_text(rw.content.strip()),
                "tw_impact": enforce_compliance_text(rw.tw_impact.strip()),
                "importance": importance,
                "sentiment": rw.sentiment,
                "tags": clean_tags,
                "category": final_category,
                "source_name": final_source,
                "source_url": raw.source_url,
                "slug": slug_value,
            }
        )

    if not rows_to_insert:
        logger.info("經 Gemini 跨來源去重後無新事件需寫入（略過重複=%d）。", skipped_dupes)
        return 0

    supabase.table("flash_news").upsert(
        rows_to_insert,
        on_conflict="hash_id",
        ignore_duplicates=True,
    ).execute()
    logger.info(
        "已成功寫入 %d 則快訊至 Supabase flash_news（略過跨來源重複=%d、含 %d 則 4★ 以上重點）。",
        len(rows_to_insert),
        skipped_dupes,
        sum(1 for r in rows_to_insert if r["importance"] >= 4),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
