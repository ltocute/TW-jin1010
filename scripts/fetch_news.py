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
    GOV_INDUSTRY_KEYWORDS,
    NEWS_MODEL_CHAIN,
    NEWS_SOURCES,
    TW_BLUE_CHIP_CODES,
    TW_TZ,
    call_gemini_with_fallback,
    configure_logging,
    enforce_compliance_text,
    fetch_tw_mops_announcements,
    get_supabase_client,
    now_tw,
    parse_roc_datetime,
    safe_http_get,
    slugify_ascii,
    warm_vercel_cache,
)

logger = configure_logging("fetch_news")

# 方案 A（盤中每 10 分鐘／離峰 30 分鐘／週末 60 分鐘）：單次送 12 則候選，精選最多 3 則上傳前端
MAX_CANDIDATES_FOR_AI = 12
MAX_UPLOAD_PER_RUN = 3
MAX_SUMMARY_CHARS = 120
MAX_NEWS_AGE_HOURS = 8
EXISTING_TITLES_HOURS = 12
EXISTING_TITLES_LIMIT = 40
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


def _is_within_freshness_window(published_iso: str, max_age_hours: int = MAX_NEWS_AGE_HOURS) -> bool:
    """硬性新鮮度防呆：僅保留最近 max_age_hours 小時內的新聞，防止舊聞反覆被掃入"""
    try:
        dt = datetime.fromisoformat(published_iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TW_TZ)
        age = now_tw() - dt.astimezone(TW_TZ)
        # 允許最多超前 2 小時（防來源時區微小誤差），超過 max_age_hours 一律視為舊聞略過
        return timedelta(hours=-2) <= age <= timedelta(hours=max_age_hours)
    except ValueError:
        return False


def _title_feature_tokens(title: str) -> set[str]:
    """萃取標題特徵：中文 2-gram + 英文/數字關鍵詞（用於跨來源高精準相似度去重）"""
    normalized = re.sub(r"【[^】]*】|\([^)]*\)", " ", title)
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", normalized)
    tokens: set[str] = set()
    for i in range(len(cjk_chars) - 1):
        tokens.add(cjk_chars[i] + cjk_chars[i + 1])
    for word in re.findall(r"[a-z0-9]{2,}", normalized.lower()):
        if word not in ("tw", "us", "the", "and", "for", "with", "from"):
            tokens.add(word)
    return tokens


def is_similar_title(title_a: str, title_b: str, threshold: float = 0.40) -> bool:
    """判斷兩則標題是否為同一事件（以 Overlap Coefficient 與 Jaccard 綜合判定）"""
    a = _title_feature_tokens(title_a)
    b = _title_feature_tokens(title_b)
    if len(a) < 2 or len(b) < 2:
        return False
    inter = len(a & b)
    if inter < 3:
        return False
    overlap_coef = inter / min(len(a), len(b))
    jaccard = inter / len(a | b)
    return overlap_coef >= threshold or jaccard >= 0.30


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

                published_iso = parse_rss_published(entry)
                if not _is_within_freshness_window(published_iso):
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
                        summary=summary[:MAX_SUMMARY_CHARS],
                        source_name=name,
                        source_url=link,
                        published_at=published_iso,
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
        if not _is_within_freshness_window(ann["published_at"], max_age_hours=16):
            continue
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
                summary=strip_html(ann["description"])[:MAX_SUMMARY_CHARS],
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
        summary=("證交所今日最新處置有價證券：" + "；".join(summary_lines))[:MAX_SUMMARY_CHARS],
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
    existing_titles: list[str] | None = None,
    limit: int = MAX_CANDIDATES_FOR_AI,
) -> list[RawNewsItem]:
    """
    依 hash_id + 標題相似度去重後，按來源分桶並以「輪流取樣 (Round-Robin)」選出最多 limit 則，
    確保政府政策、財訊、台灣主流財經媒體、官方重訊／處置股與國際半導體新聞都能均衡曝光。
    """
    known_titles = list(existing_titles or [])
    unique_items: list[RawNewsItem] = []
    seen_hashes: set[str] = set()
    for item in candidates:
        if item.hash_id in existing_hashes or item.hash_id in seen_hashes:
            continue
        if any(is_similar_title(item.title, kt) for kt in known_titles):
            continue
        seen_hashes.add(item.hash_id)
        known_titles.append(item.title)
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
    """一次查詢已存在 hash_id 與過去 3 小時最新 20 則已發佈標題（僅帶標題、不帶內文）"""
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

    since_window = (now_tw() - timedelta(hours=EXISTING_TITLES_HOURS)).isoformat(
        timespec="seconds"
    )
    recent_res = (
        supabase.table("flash_news")
        .select("title")
        .gte("published_at", since_window)
        .order("published_at", desc=True)
        .limit(EXISTING_TITLES_LIMIT)
        .execute()
    )
    recent_titles = [
        str(r["title"]).strip() for r in (recent_res.data or []) if r.get("title")
    ]
    return existing_hashes, recent_titles


def build_batch_prompt(
    items: list[RawNewsItem], existing_titles: list[str]
) -> tuple[str, str]:
    """組裝精簡的單次 Batch Prompt（嚴控字元數 <= 12,000 / 約 8,000 Tokens）"""
    today_str = now_tw().strftime("%Y-%m-%d")

    system_prompt = f"""你是「台股戰情 TW-Jin10」即時新聞匯集主編，專責篩選台美政治與財金新聞中「會實質影響台股產業鏈」的情報。
{COMPLIANCE_SYSTEM_RULE}
【台股產業鏈相關性過濾 — 最高優先級】
1. 若候選新聞與台股產業鏈（半導體、AI 伺服器、電子代工、記憶體、蘋概、航運、重電能源、軍工、生技、金融、營建、關稅貿易、匯率美債、台海地緣政治）**無明顯實質影響**（例如純地方選舉口水、娛樂消費、無關美股餐飲零售），一律設為 "skip": true！
2. 若候選新聞與 existing_titles 或同批次前面條目報導同一事件且無重大新數據，一律設為 "skip": true，絕不重複洗版。
【輸出規則】
1. 僅依標題與摘要客觀重組 1~3 句高密度繁中新聞摘要，嚴禁全文照抄。
2. 政治、關稅、央行與政府部會新聞 category 設為 macro，tw_impact 必須明確點出受惠或受影響之台股產業鏈族群（嚴禁個股買賣建議）。
3. source_name 保留精簡來源名稱（如 財訊、行政院、經濟部、鉅亨網、中央社、證交所、CNBC、Politico、BBC、Fed官方）。
4. importance 1~5（重大總經／關稅制裁／權值劇烈波動／台積電重大消息才給 4~5）；僅 skip=false 且 importance>=4 產出英文 slug（{today_str}-short-keyword），其餘 null。
5. tags 2~5 個（含台股 4 碼代號、產業鏈名稱或政策關鍵字）。"""

    payload = {
        "existing_titles": existing_titles[:EXISTING_TITLES_LIMIT],
        "candidates": [
            {
                "index": idx,
                "layer": item.layer,
                "src": item.source_name,
                "cat": item.hint_category,
                "code": item.stock_code,
                "title": item.title[:80],
                "summary": strip_html(item.summary)[:MAX_SUMMARY_CHARS],
            }
            for idx, item in enumerate(items)
        ],
    }

    user_prompt = (
        f"請去重並批次改寫以下 {len(items)} 則候選新聞：\n"
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    )
    return system_prompt, user_prompt


def rewrite_batch_with_gemini(
    items: list[RawNewsItem], existing_titles: list[str]
) -> list[Any] | None:
    """單次 Batch Prompt 呼叫 call_gemini_with_fallback（整支腳本絕對最多呼叫 1 次）"""
    BatchNewsResponse = _build_news_schemas()
    system_prompt, user_prompt = build_batch_prompt(items, existing_titles)
    total_chars = len(system_prompt) + len(user_prompt)
    est_tokens = int(total_chars * 0.65)
    logger.info(
        "[TPM 監控] 單次 Batch Prompt 總字元數=%d 字元（預估 ~%d Tokens，候選=%d 則，去重標題=%d 則），模型鏈=%s",
        total_chars,
        est_tokens,
        len(items),
        len(existing_titles),
        NEWS_MODEL_CHAIN,
    )

    parsed = call_gemini_with_fallback(
        prompt=user_prompt,
        schema=BatchNewsResponse,
        model_chain=NEWS_MODEL_CHAIN,
        system_instruction=system_prompt,
        temperature=0.2,
        logger=logger,
    )
    if parsed is None:
        return None
    return parsed.items


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def build_rule_based_fallback_rows(items: list[RawNewsItem]) -> list[dict[str, Any]]:
    """
    429 全模型鏈耗盡時之「繁體中文規則降級寫入」備援，確保快訊流不開天窗：
    - 優先保留繁體中文來源（上市櫃重訊、證交所處置股、政府部會與台灣財經媒體）
    - 嚴格通過合規關鍵字過濾，不捏造 4~5★ 標紅，僅輸出客觀原始摘要
    """
    rows: list[dict[str, Any]] = []
    for raw in items:
        # 降級模式不直接寫入純英文未翻譯新聞，維持全站繁中閱讀品質
        if not _has_cjk(raw.title):
            continue

        clean_summary = strip_html(raw.summary)[:MAX_SUMMARY_CHARS]
        content = clean_summary if len(clean_summary) >= 15 else raw.title

        importance = raw.forced_importance
        if importance is None:
            if raw.stock_code and raw.stock_code in TW_BLUE_CHIP_CODES:
                importance = 3
            else:
                importance = 2

        tags: list[str] = []
        if raw.stock_code:
            tags.append(raw.stock_code)
        for ft in raw.forced_tags:
            if ft and ft not in tags:
                tags.append(ft)
        if not tags:
            tags.append(raw.source_name)

        final_category = "macro" if raw.layer == "政府政策" else raw.hint_category
        if final_category not in ("us_market", "tw_stock", "macro", "mops", "industry"):
            final_category = "tw_stock"

        rows.append(
            {
                "hash_id": raw.hash_id,
                "published_at": raw.published_at,
                "title": enforce_compliance_text(raw.title[:60]),
                "content": enforce_compliance_text(content),
                "tw_impact": "本則為高峰限流期間之即時客觀快訊摘要，提供相關台股族群與市場動態參考。",
                "importance": importance,
                "sentiment": "neutral",
                "tags": tags[:6],
                "category": final_category,
                "source_name": raw.source_name,
                "source_url": raw.source_url,
                "slug": None,
            }
        )
    return rows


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
            all_candidates, existing_hashes=set(), limit=MAX_CANDIDATES_FOR_AI
        )
        mock_existing_titles = [
            f"既有快訊標題範例第{i}則：台股半導體與總經焦點整理"
            for i in range(1, EXISTING_TITLES_LIMIT + 1)
        ]
        sys_p, usr_p = build_batch_prompt(balanced, mock_existing_titles)
        total_chars = len(sys_p) + len(usr_p)
        est_tokens = int(total_chars * 0.65)
        api_calls = 1 if balanced else 0

        print(
            f"\n=== [DRY-RUN] fetch_news.py 方案 A 精選模式統計（單次最多上傳 {MAX_UPLOAD_PER_RUN} 則）==="
        )
        print(
            f"合計預過濾候選：{len(all_candidates)} 則 -> 送交 AI 評選候選池：{len(balanced)} 則 -> 嚴格精選上傳上限：{MAX_UPLOAD_PER_RUN} 則"
        )
        print(
            f"【TPM 煞車實測】單次 Batch Prompt 字元數：{total_chars} 字元（預估 ~{est_tokens} Tokens）"
        )
        print(
            f"【RPM 控制實測】本次預計呼叫 Gemini API 次數：{api_calls} 次 | 模型鏈：{NEWS_MODEL_CHAIN}"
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
        all_candidates,
        existing_hashes=existing_hashes,
        existing_titles=recent_titles,
        limit=MAX_CANDIDATES_FOR_AI,
    )

    if not unprocessed:
        logger.info("無未處理的新快訊，結束執行（0 次 Gemini 呼叫）。")
        return 0

    rewritten_items = rewrite_batch_with_gemini(unprocessed, recent_titles)

    if rewritten_items is None:
        logger.warning(
            "Gemini 模型鏈全數限流或失敗，啟動繁體中文規則降級寫入備援（最多 %d 則）...",
            MAX_UPLOAD_PER_RUN,
        )
        fallback_rows = build_rule_based_fallback_rows(unprocessed)[:MAX_UPLOAD_PER_RUN]
        if not fallback_rows:
            logger.warning("降級備援無可寫入之繁體中文條目，結束本次執行。")
            return 0
        supabase.table("flash_news").upsert(
            fallback_rows,
            on_conflict="hash_id",
            ignore_duplicates=True,
        ).execute()
        logger.info("已透過繁體中文規則降級寫入 %d 則快訊至 flash_news。", len(fallback_rows))
        warm_vercel_cache(logger, paths=("/",))
        return 0

    today_str = now_tw().strftime("%Y-%m-%d")
    rows_to_insert: list[dict[str, Any]] = []
    used_slugs: set[str] = set()
    accepted_titles: list[str] = list(recent_titles)
    skipped_dupes = 0

    for rw in rewritten_items:
        if rw.index < 0 or rw.index >= len(unprocessed):
            continue
        if rw.skip:
            skipped_dupes += 1
            continue

        clean_title = enforce_compliance_text(rw.title.strip()) or ""
        # 改寫後程式端二度攔截：統一轉為繁中後再與近 12 小時已發佈標題比對，徹底杜絕跨語言重複
        if any(is_similar_title(clean_title, prev_t) for prev_t in accepted_titles):
            skipped_dupes += 1
            logger.info("程式端語意相似度去重略過重複快訊：%s", clean_title)
            continue
        accepted_titles.append(clean_title)

        raw = unprocessed[rw.index]
        importance = (
            raw.forced_importance
            if raw.forced_importance is not None
            else max(1, min(5, int(rw.importance)))
        )

        slug_value: str | None = None
        if importance >= 4:
            base_slug = slugify_ascii(
                rw.slug or "",
                date_prefix=today_str,
                fallback_suffix=raw.hash_id,
            )[:80].rstrip("-")
            # 固定附加 6 碼 hash_id 短碼，確保跨批次／同主題 4★ 快訊永不觸發 flash_news_slug_key 衝突
            candidate_slug = f"{base_slug}-{raw.hash_id[:6]}"
            if candidate_slug in used_slugs:
                candidate_slug = f"{base_slug}-{raw.hash_id[:10]}"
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

    # 依「重要度高優先 + 最新發佈時間」排序，每次 30 分鐘排程精選最多 MAX_UPLOAD_PER_RUN 則影響台股產業鏈之新聞
    rows_to_insert.sort(
        key=lambda r: (int(r.get("importance", 0)), str(r.get("published_at", ""))),
        reverse=True,
    )
    rows_to_insert = rows_to_insert[:MAX_UPLOAD_PER_RUN]

    try:
        supabase.table("flash_news").upsert(
            rows_to_insert,
            on_conflict="hash_id",
            ignore_duplicates=True,
        ).execute()
        written_count = len(rows_to_insert)
    except Exception as exc:
        logger.warning("整批寫入 flash_news 發生異常，改採逐筆寫入隔離異常列: %s", exc)
        written_count = 0
        for row in rows_to_insert:
            try:
                supabase.table("flash_news").upsert(
                    row,
                    on_conflict="hash_id",
                    ignore_duplicates=True,
                ).execute()
                written_count += 1
            except Exception as row_exc:
                logger.warning(
                    "略過單筆寫入失敗 (slug=%s): %s", row.get("slug"), row_exc
                )

    logger.info(
        "已成功寫入 %d/%d 則快訊至 Supabase flash_news（略過跨來源重複=%d、含 %d 則 4★ 以上重點）。",
        written_count,
        len(rows_to_insert),
        skipped_dupes,
        sum(1 for r in rows_to_insert if r["importance"] >= 4),
    )
    if written_count > 0:
        warm_vercel_cache(logger, paths=("/",))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
