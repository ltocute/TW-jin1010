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
import concurrent.futures
import hashlib
import html
import json
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

try:
    import feedparser
except ImportError:
    feedparser = None  # type: ignore[assignment]

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import (
    COMPLIANCE_SYSTEM_RULE,
    DEFAULT_HEADERS,
    GOV_INDUSTRY_KEYWORDS,
    NEWS_MODEL_CHAIN,
    NEWS_SOURCES,
    REPO_ROOT,
    TW_BLUE_CHIP_CODES,
    TW_TZ,
    call_gemini_with_fallback,
    configure_logging,
    enforce_compliance_text,
    fetch_tw_mops_announcements,
    get_source_tier,
    get_supabase_client,
    now_tw,
    parse_roc_datetime,
    safe_http_get,
    slugify_ascii,
    warm_vercel_cache,
)

logger = configure_logging("fetch_news")

# Phase 1 效能與成本極限優化：本地預打分篩選 Top 6 送 AI、最多 5 則全數入庫（消除「寫 12 丟 9」75% Token 浪費）
MAX_CANDIDATES_FOR_AI = 6
MAX_UPLOAD_PER_RUN = 5
MAX_PER_SOURCE_IN_BATCH = 2
MAX_SUMMARY_CHARS = 120
MAX_NEWS_AGE_HOURS = 8
EXISTING_TITLES_HOURS = 12
EXISTING_TITLES_LIMIT = 40
RSS_MAX_WORKERS = 16
RSS_MAX_BYTES = 65536  # 64 KB 串流截斷：完整保留各站最新 8~10 則，大幅節省頻寬與 XML 解析時間
RSS_HTTP_CACHE_PATH = REPO_ROOT / ".cache" / "rss_http_cache.json"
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

# 追蹤參數黑名單（網址正規化去重用）
TRACKING_QUERY_PARAMS: frozenset[str] = frozenset(
    {"fbclid", "gclid", "dclid", "ref", "from", "source", "ocid", "mc_cid", "mc_eid"}
)

# 本地規則式關鍵字對照表（Gemini 429 / 超時降級時萃取股票代號與題材標籤）
LOCAL_STOCK_KEYWORD_MAP: tuple[tuple[str, str], ...] = (
    ("台積電", "2330"),
    ("tsmc", "2330"),
    ("鴻海", "2317"),
    ("聯發科", "2454"),
    ("廣達", "2382"),
    ("台達電", "2308"),
    ("緯創", "3231"),
    ("緯穎", "6669"),
    ("大立光", "3008"),
    ("聯電", "2303"),
    ("日月光", "3711"),
    ("長榮", "2603"),
    ("陽明", "2609"),
    ("萬海", "2615"),
    ("富邦金", "2881"),
    ("國泰金", "2882"),
    ("中信金", "2891"),
    ("兆豐金", "2886"),
    ("中華電", "2412"),
    ("奇鋐", "3017"),
    ("華碩", "2357"),
    ("技嘉", "2376"),
    ("瑞昱", "2379"),
    ("智邦", "2345"),
    ("聯詠", "3034"),
    ("欣興", "3037"),
    ("世芯", "3661"),
    ("南亞科", "2408"),
    ("群聯", "8299"),
    ("世界先進", "5347"),
    ("環球晶", "6488"),
    ("輝達", "NVDA"),
    ("nvidia", "NVDA"),
    ("美光", "MU"),
    ("micron", "MU"),
    ("超微", "AMD"),
    ("博通", "AVGO"),
    ("蘋果", "AAPL"),
    ("apple", "AAPL"),
    ("艾司摩爾", "ASML"),
    ("asml", "ASML"),
    ("英特爾", "INTC"),
    ("高通", "QCOM"),
    ("微軟", "MSFT"),
)

LOCAL_THEME_KEYWORD_MAP: tuple[tuple[str, str], ...] = (
    ("cowos", "先進封裝"),
    ("先進封裝", "先進封裝"),
    ("半導體", "半導體"),
    ("晶圓", "半導體"),
    ("晶片", "半導體"),
    ("ai伺服器", "AI伺服器"),
    ("gb200", "AI伺服器"),
    ("伺服器", "AI伺服器"),
    ("液冷", "散熱"),
    ("散熱", "散熱"),
    ("hbm", "記憶體"),
    ("dram", "記憶體"),
    ("nand", "記憶體"),
    ("記憶體", "記憶體"),
    ("關稅", "關稅貿易"),
    ("出口管制", "出口管制"),
    ("制裁", "關稅貿易"),
    ("聯準會", "Fed利率"),
    ("fomc", "Fed利率"),
    ("降息", "Fed利率"),
    ("升息", "Fed利率"),
    ("央行", "央行政策"),
    ("cpi", "通膨數據"),
    ("pce", "通膨數據"),
    ("非農", "美國就業"),
    ("匯率", "匯率美債"),
    ("新台幣", "匯率美債"),
    ("殖利率", "匯率美債"),
    ("航運", "航運"),
    ("運價", "航運"),
    ("scfi", "航運"),
    ("重電", "重電能源"),
    ("電力", "重電能源"),
    ("電價", "重電能源"),
    ("軍工", "軍工"),
    ("處置", "處置股"),
    ("重訊", "重訊"),
    ("外資", "外資動向"),
    ("法說", "法說會"),
)

SENTIMENT_POSITIVE_TERMS: tuple[str, ...] = (
    "上調", "優於預期", "新高", "成長", "擴產", "放量", "勁揚", "大漲", "受惠", "年增", "季增", "追加訂單",
)
SENTIMENT_NEGATIVE_TERMS: tuple[str, ...] = (
    "下修", "低於預期", "下滑", "承壓", "警示", "衰退", "大跌", "重挫", "制裁", "關稅提高", "年減", "虧損", "處置",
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
    resonance_count: int = 1
    priority_score: float = 0.0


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
        sentiment_score: float = Field(
            default=0.0,
            ge=-1.0,
            le=1.0,
            description="數值型情緒分數（-1.0 極偏空 ~ 0.0 中立 ~ +1.0 極偏多）",
        )
        stock_codes: list[str] = Field(
            default_factory=list,
            description="相關股票代號陣列（台股4碼如 '2330' 或美股代號如 'NVDA'）",
        )
        theme_tags: list[str] = Field(
            default_factory=list,
            description="2~4個題材或政策標籤陣列，例如 ['先進封裝', 'AI伺服器', '關稅貿易']",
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


def normalize_url(source_url: str) -> str:
    """網址正規化：小寫 scheme/host、移除追蹤參數與 fragment、去除尾端斜線"""
    raw = (source_url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        if not parsed.scheme or not parsed.netloc:
            return raw.lower().rstrip("/")
        clean_params = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith("utm_") and k.lower() not in TRACKING_QUERY_PARAMS
        ]
        clean_params.sort()
        path = parsed.path.rstrip("/") or "/"
        return urlunparse(
            (
                parsed.scheme.lower(),
                parsed.netloc.lower(),
                path,
                "",
                urlencode(clean_params),
                "",
            )
        )
    except Exception:
        return raw.lower().rstrip("/")


def normalize_title(title: str) -> str:
    """標題正規化：全形轉半形、移除來源括號前綴與標點符號、壓縮空白並轉小寫"""
    text = unicodedata.normalize("NFKC", title or "")
    text = re.sub(r"【[^】]*】|\[[^\]]*\]", " ", text)
    # 去除新聞末尾常見媒體後綴，如 " - 經濟日報" 或 " | 鉅亨網"
    text = re.sub(r"\s*[-|｜–—]\s*[^-|｜–—]{1,14}$", "", text)
    text = re.sub(r"[\s\W_]+", " ", text.lower(), flags=re.UNICODE)
    return text.strip()


def make_hash_id(source_url: str, title: str) -> str:
    """第一層去重 Hash：對正規化網址與正規化標題計算 SHA-256"""
    raw = f"{normalize_url(source_url)}|{normalize_title(title)}"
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
    normalized = normalize_title(title)
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", normalized)
    tokens: set[str] = set()
    for i in range(len(cjk_chars) - 1):
        tokens.add(cjk_chars[i] + cjk_chars[i + 1])
    for word in re.findall(r"[a-z0-9]{2,}", normalized):
        if word not in ("tw", "us", "the", "and", "for", "with", "from"):
            tokens.add(word)
    return tokens


def compute_simhash(tokens: set[str]) -> int:
    """計算 64-bit SimHash 指紋（使用 blake2b 確保跨執行結果一致）"""
    if not tokens:
        return 0
    weights = [0] * 64
    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "big")
        for bit in range(64):
            if val & (1 << bit):
                weights[bit] += 1
            else:
                weights[bit] -= 1
    fingerprint = 0
    for bit, w in enumerate(weights):
        if w > 0:
            fingerprint |= 1 << bit
    return fingerprint


def hamming_distance(hash_a: int, hash_b: int) -> int:
    return (hash_a ^ hash_b).bit_count()


def title_similarity_metrics(
    title_a: str,
    title_b: str,
    *,
    overlap_threshold: float = 0.45,
    jaccard_threshold: float = 0.30,
    simhash_max_hamming: int = 8,
) -> dict[str, Any]:
    """第二層去重：綜合計算 Jaccard、Overlap Coefficient 與 64-bit SimHash 漢明距離"""
    a = _title_feature_tokens(title_a)
    b = _title_feature_tokens(title_b)
    if len(a) < 2 or len(b) < 2:
        return {
            "is_duplicate": False,
            "jaccard": 0.0,
            "overlap": 0.0,
            "hamming": 64,
            "reason": "too_short",
        }
    inter = len(a & b)
    union = len(a | b)
    jaccard = inter / union if union else 0.0
    overlap = inter / min(len(a), len(b))
    sh_a = compute_simhash(a)
    sh_b = compute_simhash(b)
    ham = hamming_distance(sh_a, sh_b)

    reason = "distinct"
    is_dup = False
    if inter >= 3 and jaccard >= jaccard_threshold:
        is_dup, reason = True, "jaccard"
    elif inter >= 3 and overlap >= overlap_threshold:
        is_dup, reason = True, "overlap"
    elif len(a) >= 5 and len(b) >= 5 and inter >= 2 and ham <= simhash_max_hamming:
        is_dup, reason = True, "simhash"

    return {
        "is_duplicate": is_dup,
        "jaccard": round(jaccard, 4),
        "overlap": round(overlap, 4),
        "hamming": ham,
        "reason": reason,
    }


def is_similar_title(title_a: str, title_b: str, threshold: float = 0.45) -> bool:
    """判斷兩則標題是否為同一事件（Jaccard + Overlap + SimHash 綜合判定）"""
    return bool(
        title_similarity_metrics(title_a, title_b, overlap_threshold=threshold)[
            "is_duplicate"
        ]
    )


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


def _load_http_cache() -> dict[str, dict[str, str]]:
    if not RSS_HTTP_CACHE_PATH.exists():
        return {}
    try:
        data = json.loads(RSS_HTTP_CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_http_cache(cache: dict[str, dict[str, str]]) -> None:
    try:
        RSS_HTTP_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        RSS_HTTP_CACHE_PATH.write_text(
            json.dumps(cache, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.debug("寫入 RSS HTTP 304 快取失敗（略過）: %s", exc)


def select_active_rss_sources(
    tier_mode: str = "auto",
    current: datetime | None = None,
) -> list[dict[str, Any]]:
    """
    依時段分層挑選本輪要抓取的 RSS 來源：
    - all   ：強制全量抓取（44 站）
    - tier0 ：僅抓高頻即時突發源（12 站）
    - auto  ：
      * Tier 0（12 站）：每輪必抓
      * Tier 1（18 站）：每 30 分鐘（分鐘落在 00~09 或 30~39）或週末抓取
      * Tier 2（14 站）：每小時（分鐘 < 15）抓取；行政院院會僅週四台灣 11:00–18:59 抓取
    """
    if tier_mode == "all":
        return list(NEWS_SOURCES)

    now = (current or now_tw()).astimezone(TW_TZ)
    is_weekend = now.weekday() >= 5
    minute = now.minute
    include_tier1 = tier_mode != "tier0" and (
        is_weekend or minute < 10 or (30 <= minute < 40)
    )
    include_tier2 = tier_mode != "tier0" and (minute < 15)

    active: list[dict[str, Any]] = []
    for src in NEWS_SOURCES:
        name = str(src["name"])
        tier = get_source_tier(name)
        if name == "行政院院會":
            # 行政院院會每週四召開，平時下載高達 914 KB 卻 0 產出
            if include_tier2 and now.weekday() == 3 and 11 <= now.hour <= 18:
                active.append(src)
            continue
        if tier == 0:
            active.append(src)
        elif tier == 1 and include_tier1:
            active.append(src)
        elif tier == 2 and include_tier2:
            active.append(src)
    return active


def should_fetch_mops(tier_mode: str, current: datetime) -> bool:
    if tier_mode == "all":
        return True
    now = current.astimezone(TW_TZ)
    is_weekday = now.weekday() < 5
    # 平日台灣 07:30–19:00 盤前至盤後重訊高峰每輪必抓；其餘僅每小時檢查一次
    if is_weekday and (7 <= now.hour <= 19):
        return True
    return now.minute < 15


def should_fetch_punish(tier_mode: str, current: datetime) -> bool:
    if tier_mode == "all":
        return True
    now = current.astimezone(TW_TZ)
    # 證交所處置股僅平日收盤後約 17:30–19:30 公告，其餘時間 0 請求
    return now.weekday() < 5 and 17 <= now.hour <= 20


def fetch_rss_layers(
    *,
    tier_mode: str = "auto",
    use_http_cache: bool = True,
) -> tuple[list[RawNewsItem], list[SourceStat], dict[str, Any]]:
    """
    併發抓取分層 RSS 來源（ThreadPoolExecutor + 連線池 + 64KB 串流截斷 + HTTP 304 條件請求）。
    回傳 (items, stats, perf_metrics)
    """
    t_start = time.perf_counter()
    stats: list[SourceStat] = []
    active_sources = select_active_rss_sources(tier_mode=tier_mode)
    metrics: dict[str, Any] = {
        "active_sources": len(active_sources),
        "total_sources": len(NEWS_SOURCES),
        "http_304": 0,
        "total_bytes": 0,
        "elapsed_sec": 0.0,
    }

    if feedparser is None:
        logger.warning(
            "未安裝 feedparser，略過 RSS 抓取（請執行 pip install -r scripts/requirements-news.txt）。"
        )
        for src in active_sources:
            stats.append(SourceStat(src["layer"], src["name"], 0, 0, "no_feedparser"))
        return [], stats, metrics

    http_cache = _load_http_cache() if use_http_cache else {}
    cache_dirty = False

    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)
    adapter = requests.adapters.HTTPAdapter(
        pool_connections=RSS_MAX_WORKERS + 4,
        pool_maxsize=RSS_MAX_WORKERS + 4,
    )
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    def _fetch_one(src: dict[str, Any]) -> tuple[list[RawNewsItem], SourceStat, int, bool, tuple[str, dict[str, str]] | None]:
        name = str(src["name"])
        layer = str(src["layer"])
        url = str(src["url"])
        require_gov_filter = bool(src.get("require_gov_filter", False))
        max_entries = int(src.get("max_entries", 10))

        req_headers: dict[str, str] = {}
        cached_meta = http_cache.get(url)
        if cached_meta:
            if cached_meta.get("etag"):
                req_headers["If-None-Match"] = cached_meta["etag"]
            if cached_meta.get("last_modified"):
                req_headers["If-Modified-Since"] = cached_meta["last_modified"]

        try:
            with session.get(url, headers=req_headers, timeout=8, stream=True) as resp:
                if resp.status_code == 304:
                    return [], SourceStat(layer, name, 0, 0, "304"), 0, True, None
                resp.raise_for_status()

                chunks: list[bytes] = []
                received = 0
                for chunk in resp.iter_content(chunk_size=16384):
                    if not chunk:
                        continue
                    chunks.append(chunk)
                    received += len(chunk)
                    if received >= RSS_MAX_BYTES:
                        break
                raw_bytes = b"".join(chunks)

                new_cache_entry: tuple[str, dict[str, str]] | None = None
                etag = (resp.headers.get("ETag") or "").strip()
                last_mod = (resp.headers.get("Last-Modified") or "").strip()
                if etag or last_mod:
                    new_cache_entry = (url, {"etag": etag, "last_modified": last_mod})
        except requests.RequestException as exc:
            logger.warning("來源抓取失敗（略過不中斷） [%s] %s -> %s", name, url, exc)
            return [], SourceStat(layer, name, 0, 0, "http_error"), 0, False, None

        try:
            feed = feedparser.parse(raw_bytes)
            entries = (feed.entries or [])[:max_entries]
            raw_count = len(entries)
            kept_items: list[RawNewsItem] = []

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

                kept_items.append(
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

            return (
                kept_items,
                SourceStat(layer, name, raw_count, len(kept_items), "ok"),
                received,
                False,
                new_cache_entry,
            )
        except Exception as exc:
            logger.warning("解析 RSS 失敗 [%s]（略過不中斷）: %s", name, exc)
            return [], SourceStat(layer, name, 0, 0, "parse_error"), received, False, None

    items: list[RawNewsItem] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=RSS_MAX_WORKERS) as executor:
        for kept_items, stat, nbytes, is_304, new_entry in executor.map(
            _fetch_one, active_sources
        ):
            items.extend(kept_items)
            stats.append(stat)
            metrics["total_bytes"] += nbytes
            if is_304:
                metrics["http_304"] += 1
            if new_entry is not None:
                url_key, meta_val = new_entry
                if http_cache.get(url_key) != meta_val:
                    http_cache[url_key] = meta_val
                    cache_dirty = True

    session.close()
    if use_http_cache and cache_dirty:
        _save_http_cache(http_cache)

    metrics["elapsed_sec"] = round(time.perf_counter() - t_start, 2)
    logger.info(
        "RSS 併發抓取完成（mode=%s｜啟用 %d/%d 站｜HTTP 304=%d｜流量 %.1f KB｜耗時 %.2fs｜預過濾保留=%d 則）",
        tier_mode,
        metrics["active_sources"],
        metrics["total_sources"],
        metrics["http_304"],
        metrics["total_bytes"] / 1024.0,
        metrics["elapsed_sec"],
        len(items),
    )
    return items, stats, metrics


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


def score_candidate_item(item: RawNewsItem, *, now: datetime | None = None) -> float:
    """
    本地優先度打分（零 AI 成本）：
    - 跨來源共鳴度（越多媒體同時報導同一事件，代表事件越重大）
    - 台股 30 檔權值股與美股科技核心命中
    - 重大政策／總經／產業鏈關鍵字命中
    - 時效衰減加權（越新分數越高）
    """
    text = f"{item.title} {item.summary}"
    meta = extract_rule_based_metadata(text, base_stock_code=item.stock_code)

    score = 0.0
    # 1. 跨來源共鳴度（每多一家獨立來源報導 +4 分，最高 +12）
    score += min(3, max(0, item.resonance_count - 1)) * 4.0

    # 2. 藍籌／核心權值與美股關鍵個股命中
    blue_chip_hits = sum(
        1 for c in meta["stock_codes"] if c in TW_BLUE_CHIP_CODES or c in ("NVDA", "TSM", "MU", "AAPL", "AMD", "AVGO", "ASML")
    )
    score += min(3, blue_chip_hits) * 3.0

    # 3. 產業題材／總經政策關鍵字
    score += min(3, len(meta["theme_tags"])) * 1.5

    # 4. 官方重訊與強制重要度加權
    if item.layer == "官方重訊與處置":
        score += 3.5
    if item.forced_importance is not None and item.forced_importance >= 3:
        score += 2.0

    # 5. 時效加權（1 小時內 +2.5、3 小時內 +1.5、超過 6 小時 +0）
    ref_now = (now or now_tw()).astimezone(TW_TZ)
    try:
        pub_dt = datetime.fromisoformat(item.published_at)
        if pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=TW_TZ)
        age_hours = max(0.0, (ref_now - pub_dt.astimezone(TW_TZ)).total_seconds() / 3600.0)
        if age_hours <= 1.0:
            score += 2.5
        elif age_hours <= 3.0:
            score += 1.5
        elif age_hours <= 6.0:
            score += 0.5
    except ValueError:
        pass

    return round(score, 2)


def select_balanced_candidates(
    candidates: list[RawNewsItem],
    *,
    existing_hashes: set[str],
    existing_titles: list[str] | None = None,
    limit: int = MAX_CANDIDATES_FOR_AI,
    dedup_stats: dict[str, int] | None = None,
) -> list[RawNewsItem]:
    """
    雙層去重 + 跨來源共鳴度計算 + 本地優先度預打分（寫入與呼叫 AI 之前執行）：
    - 第一層：正規化網址 + 正規化標題 Hash 比對（DB 已存在或批次重複直接跳過）
    - 第二層：Jaccard / Overlap / SimHash 比對；若命中本批次已保留事件且來自不同來源，
      累計 resonance_count（跨來源共鳴度）以提升真正重大突發事件排序！
    - 預打分排序後選出 Top limit 則（單一來源最多 MAX_PER_SOURCE_IN_BATCH 則防洗版）。
    """
    db_titles = list(existing_titles or [])
    unique_items: list[RawNewsItem] = []
    unique_sources_per_item: list[set[str]] = []
    seen_hashes: set[str] = set()
    layer1_dupes = 0
    layer2_dupes = 0

    for item in candidates:
        if item.hash_id in existing_hashes or item.hash_id in seen_hashes:
            layer1_dupes += 1
            continue

        # 2a. 先比對資料庫近 12 小時已發佈標題（重複直接過濾）
        if any(title_similarity_metrics(item.title, dt)["is_duplicate"] for dt in db_titles):
            layer2_dupes += 1
            continue

        # 2b. 再比對本批次已收錄候選（若來自不同媒體，累計跨來源共鳴度！）
        matched_idx: int | None = None
        for idx, kept in enumerate(unique_items):
            metric = title_similarity_metrics(item.title, kept.title)
            if metric["is_duplicate"]:
                matched_idx = idx
                break
        if matched_idx is not None:
            layer2_dupes += 1
            if item.source_name not in unique_sources_per_item[matched_idx]:
                unique_sources_per_item[matched_idx].add(item.source_name)
                unique_items[matched_idx].resonance_count += 1
            continue

        seen_hashes.add(item.hash_id)
        unique_items.append(item)
        unique_sources_per_item.append({item.source_name})

    if dedup_stats is not None:
        dedup_stats["layer1_hash_dupes"] = layer1_dupes
        dedup_stats["layer2_sim_dupes"] = layer2_dupes
        dedup_stats["unique_after_dedup"] = len(unique_items)

    ref_now = now_tw()
    for item in unique_items:
        item.priority_score = score_candidate_item(item, now=ref_now)

    # 依本地優先度由高到低、同分依時間由新到舊排序，並套用單一來源上限防洗版
    unique_items.sort(
        key=lambda x: (x.priority_score, x.published_at),
        reverse=True,
    )

    selected: list[RawNewsItem] = []
    source_counts: dict[str, int] = {}
    for item in unique_items:
        if len(selected) >= limit:
            break
        if source_counts.get(item.source_name, 0) >= MAX_PER_SOURCE_IN_BATCH:
            continue
        source_counts[item.source_name] = source_counts.get(item.source_name, 0) + 1
        selected.append(item)

    selected.sort(key=lambda x: (x.priority_score, x.published_at), reverse=True)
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
5. 必填精簡結構化欄位（免重複輸出）：
   - stock_codes：相關股票代號陣列（台股 4 碼如 ['2330'] 或美股代號如 ['NVDA']）。
   - theme_tags：2~4 個題材或政策標籤陣列（如 ['先進封裝', 'AI伺服器', '關稅貿易']）。
   - sentiment_score：-1.0 ~ +1.0 數值分數（利多 +0.3~+1.0、中立 -0.29~+0.29、利空 -1.0~-0.3）。"""

    payload = {
        "existing_titles": existing_titles[:EXISTING_TITLES_LIMIT],
        "candidates": [
            {
                "index": idx,
                "layer": item.layer,
                "src": item.source_name,
                "cat": item.hint_category,
                "code": item.stock_code,
                "buzz": item.resonance_count,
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


def extract_rule_based_metadata(text: str, *, base_stock_code: str | None = None) -> dict[str, Any]:
    """本地規則式萃取基礎股票代號、題材標籤與客觀情緒分數（Gemini 429／超時降級用）"""
    raw = text or ""
    lowered = raw.lower()

    stock_codes: list[str] = []
    if base_stock_code:
        stock_codes.append(base_stock_code.strip().upper())

    for code in re.findall(r"(?<!\d)(\d{4})(?!\d)", raw):
        if code in TW_BLUE_CHIP_CODES and code not in stock_codes:
            stock_codes.append(code)

    for kw, code in LOCAL_STOCK_KEYWORD_MAP:
        if kw.lower() in lowered and code not in stock_codes:
            stock_codes.append(code)

    theme_tags: list[str] = []
    for kw, tag in LOCAL_THEME_KEYWORD_MAP:
        if kw.lower() in lowered and tag not in theme_tags:
            theme_tags.append(tag)

    pos_hits = sum(1 for kw in SENTIMENT_POSITIVE_TERMS if kw in raw)
    neg_hits = sum(1 for kw in SENTIMENT_NEGATIVE_TERMS if kw in raw)
    raw_score = (pos_hits - neg_hits) * 0.25
    sentiment_score = max(-0.8, min(0.8, round(raw_score, 2)))
    if sentiment_score >= 0.25:
        sentiment = "bullish"
    elif sentiment_score <= -0.25:
        sentiment = "bearish"
    else:
        sentiment = "neutral"

    return {
        "stock_codes": stock_codes[:5],
        "theme_tags": theme_tags[:4],
        "sentiment": sentiment,
        "sentiment_score": sentiment_score,
    }


def build_rule_based_fallback_rows(items: list[RawNewsItem]) -> list[dict[str, Any]]:
    """
    429 限流／超時降級備援：
    - 優先保留繁體中文來源（上市櫃重訊、證交所處置股、政府部會與台灣財經媒體）
    - 以本地規則式關鍵字／台股代號對照表萃取基礎標籤與情緒分數
    - 標記 ai_status = 'pending_ai' 寫入資料庫，待後續輕量補跑函式回填 AI 摘要
    """
    rows: list[dict[str, Any]] = []
    for raw in items:
        # 降級模式不直接寫入純英文未翻譯新聞，維持全站繁中閱讀品質
        if not _has_cjk(raw.title):
            continue

        clean_summary = strip_html(raw.summary)[:MAX_SUMMARY_CHARS]
        content = clean_summary if len(clean_summary) >= 15 else raw.title
        extracted = extract_rule_based_metadata(
            f"{raw.title} {clean_summary}",
            base_stock_code=raw.stock_code,
        )

        importance = raw.forced_importance
        if importance is None:
            if raw.stock_code and raw.stock_code in TW_BLUE_CHIP_CODES:
                importance = 3
            elif any(code in TW_BLUE_CHIP_CODES for code in extracted["stock_codes"]):
                importance = 3
            else:
                importance = 2

        tags: list[str] = []
        for t in (*extracted["stock_codes"], *raw.forced_tags, *extracted["theme_tags"]):
            if t and t not in tags:
                tags.append(t)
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
                "tw_impact": "本則為 AI 限流／超時降級期間之規則式摘要（待補跑 AI 解讀），僅供市場動態參考。",
                "importance": importance,
                "sentiment": extracted["sentiment"],
                "sentiment_score": extracted["sentiment_score"],
                "tags": tags[:6],
                "category": final_category,
                "source_name": raw.source_name,
                "source_url": raw.source_url,
                "slug": None,
                "ai_status": "pending_ai",
            }
        )
    return rows


def _strip_optional_columns(rows: list[dict[str, Any]], cols: tuple[str, ...]) -> list[dict[str, Any]]:
    return [{k: v for k, v in r.items() if k not in cols} for r in rows]


def _is_missing_column_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "pgrst204" in msg or "does not exist" in msg or "could not find the" in msg


def _safe_upsert_flash_news(supabase, rows: list[dict[str, Any]], *, ignore_duplicates: bool = True) -> int:
    """安全寫入 flash_news；若遠端尚未執行 add_ai_status.sql，自動移除選用欄位重試避免中斷"""
    if not rows:
        return 0
    try:
        supabase.table("flash_news").upsert(
            rows,
            on_conflict="hash_id",
            ignore_duplicates=ignore_duplicates,
        ).execute()
        return len(rows)
    except Exception as exc:
        if _is_missing_column_error(exc):
            logger.warning(
                "偵測到遠端 flash_news 尚未套用 add_ai_status.sql（缺少 ai_status / sentiment_score），自動降級移除選用欄位重試。"
            )
            compat_rows = _strip_optional_columns(rows, ("ai_status", "sentiment_score"))
            supabase.table("flash_news").upsert(
                compat_rows,
                on_conflict="hash_id",
                ignore_duplicates=ignore_duplicates,
            ).execute()
            return len(compat_rows)
        raise


def _merge_structured_tags(
    rw: Any,
    raw: RawNewsItem,
) -> list[str]:
    merged: list[str] = []
    candidates = [
        raw.stock_code or "",
        *list(getattr(rw, "stock_codes", None) or []),
        *list(raw.forced_tags),
        *list(getattr(rw, "theme_tags", None) or []),
        *list(getattr(rw, "tags", None) or []),
    ]
    for item in candidates:
        clean = str(item).strip()
        if clean and clean not in merged:
            merged.append(clean)
    return merged[:8]


def backfill_pending_ai(supabase, limit: int = 8) -> int:
    """輕量補跑 ai_status='pending_ai' 之歷史快訊（單次最多 1 次 Gemini Batch 呼叫）"""
    try:
        res = (
            supabase.table("flash_news")
            .select("id, hash_id, published_at, title, content, source_name, source_url, category, tags")
            .eq("ai_status", "pending_ai")
            .order("published_at", desc=False)
            .limit(limit)
            .execute()
        )
    except Exception as exc:
        if _is_missing_column_error(exc):
            logger.info("flash_news 尚未建立 ai_status 欄位，略過 pending_ai 補跑。")
            return 0
        logger.warning("查詢 pending_ai 失敗（略過不中斷）: %s", exc)
        return 0

    pending_rows = res.data or []
    if not pending_rows:
        logger.info("目前無 pending_ai 待補跑快訊。")
        return 0

    raw_items: list[RawNewsItem] = []
    for row in pending_rows:
        raw_items.append(
            RawNewsItem(
                hash_id=str(row.get("hash_id", "")),
                title=str(row.get("title", "")),
                summary=str(row.get("content", ""))[:MAX_SUMMARY_CHARS],
                source_name=str(row.get("source_name") or "市場整理"),
                source_url=str(row.get("source_url") or ""),
                published_at=str(row.get("published_at") or now_tw().isoformat(timespec="seconds")),
                hint_category=str(row.get("category") or "tw_stock"),
                layer="補跑佇列",
            )
        )

    logger.info("啟動 pending_ai 輕量補跑：待處理 %d 則（1 次 Batch 呼叫）...", len(raw_items))
    rewritten = rewrite_batch_with_gemini(raw_items, existing_titles=[])
    if not rewritten:
        logger.warning("pending_ai 補跑仍遇 429／超時，保留 pending_ai 狀態待下次重試。")
        return 0

    updated = 0
    for rw in rewritten:
        if rw.index < 0 or rw.index >= len(pending_rows):
            continue
        target_row = pending_rows[rw.index]
        raw = raw_items[rw.index]
        summary_text = (rw.content or raw.summary).strip()
        payload = {
            "title": enforce_compliance_text((rw.title or raw.title).strip()),
            "content": enforce_compliance_text(summary_text),
            "tw_impact": enforce_compliance_text(rw.tw_impact.strip()),
            "importance": max(1, min(5, int(rw.importance))),
            "sentiment": rw.sentiment,
            "sentiment_score": round(max(-1.0, min(1.0, float(rw.sentiment_score))), 2),
            "tags": _merge_structured_tags(rw, raw),
            "ai_status": "completed",
        }
        try:
            supabase.table("flash_news").update(payload).eq("id", target_row["id"]).execute()
            updated += 1
        except Exception as exc:
            logger.warning("補跑單筆更新失敗 (id=%s): %s", target_row.get("id"), exc)

    logger.info("pending_ai 補跑完成：已回填 %d/%d 則。", updated, len(pending_rows))
    return updated


def run_local_self_checks() -> bool:
    """本地離線驗證：雙層去重、Batch JSON 結構化解析、429/超時模擬降級"""
    print("\n=== [SELF-CHECK] 雙層去重 / Batch JSON 解析 / 429 模擬降級驗證 ===")

    # 1. 第一層去重：正規化網址與標題 Hash
    h1 = make_hash_id(
        "https://News.Example.com/article/123/?utm_source=rss&fbclid=abc#top",
        "【快訊】台積電 (2330.TW) 擴充 CoWoS 產能 - 經濟日報",
    )
    h2 = make_hash_id(
        "https://news.example.com/article/123",
        "台積電 (2330.TW) 擴充 CoWoS 產能",
    )
    assert h1 == h2, f"Layer 1 Hash 正規化失敗: {h1} != {h2}"
    print("  [PASS] 第一層去重：正規化 URL (utm/fbclid/slash) + 標題 Hash 完全一致")

    # 2. 第二層去重：Jaccard + SimHash 相似標題攔截
    t_orig = "輝達 GB200 伺服器出貨放量，鴻海與廣達營收動能受市場關注"
    t_dup = "輝達 GB200 伺服器出貨放量 鴻海廣達營收動能成為市場關注焦點"
    t_diff = "台灣央行今日下午舉行理監事會議，市場關注房市信用管制評估"
    m_dup = title_similarity_metrics(t_orig, t_dup)
    m_diff = title_similarity_metrics(t_orig, t_diff)
    assert m_dup["is_duplicate"], f"Layer 2 應攔截相似標題: {m_dup}"
    assert not m_diff["is_duplicate"], f"Layer 2 不應誤殺無關新聞: {m_diff}"
    print(
        f"  [PASS] 第二層去重：相似新聞命中 ({m_dup['reason']} jaccard={m_dup['jaccard']}, hamming={m_dup['hamming']}) / 無關新聞放行"
    )

    # 3. 雙層去重整合測試 (select_balanced_candidates)
    sample_raw = [
        RawNewsItem(
            hash_id=h1,
            title=t_orig,
            summary="北美雲端大廠持續增加 AI 伺服器資本支出，帶動鴻海 (2317.TW) 與廣達 (2382.TW) 出貨動能。",
            source_name="鉅亨網",
            source_url="https://news.example.com/a1",
            published_at=now_tw().isoformat(timespec="seconds"),
            hint_category="industry",
            layer="台灣財經媒體",
        ),
        RawNewsItem(
            hash_id=h2,
            title=t_orig,
            summary="重複 Hash 測試",
            source_name="Yahoo台股",
            source_url="https://news.example.com/a1?utm_source=fb",
            published_at=now_tw().isoformat(timespec="seconds"),
            hint_category="industry",
            layer="台灣財經媒體",
        ),
        RawNewsItem(
            hash_id=make_hash_id("https://news.example.com/a2", t_dup),
            title=t_dup,
            summary="重複標題相似度測試",
            source_name="中央社",
            source_url="https://news.example.com/a2",
            published_at=now_tw().isoformat(timespec="seconds"),
            hint_category="industry",
            layer="台灣財經媒體",
        ),
        RawNewsItem(
            hash_id=make_hash_id("https://news.example.com/a3", t_diff),
            title=t_diff,
            summary="央行政策與金融營建觀察",
            source_name="經濟日報",
            source_url="https://news.example.com/a3",
            published_at=now_tw().isoformat(timespec="seconds"),
            hint_category="macro",
            layer="政府政策",
        ),
    ]
    d_stats: dict[str, int] = {}
    selected = select_balanced_candidates(
        sample_raw, existing_hashes=set(), limit=10, dedup_stats=d_stats
    )
    assert len(selected) == 2, f"應保留 2 則不重複新聞，實際 {len(selected)}"
    assert d_stats["layer1_hash_dupes"] == 1 and d_stats["layer2_sim_dupes"] == 1
    assert selected[0].resonance_count == 2, f"跨媒體相同事件應累計共鳴度=2，實際 {selected[0].resonance_count}"
    assert selected[0].priority_score > selected[1].priority_score, "高共鳴＋權值題材新聞分數應排第一"
    print(
        f"  [PASS] 候選池去重＋跨源共鳴預打分：4 -> {len(selected)} 則 "
        f"(L1={d_stats['layer1_hash_dupes']}, L2={d_stats['layer2_sim_dupes']}, Top1共鳴={selected[0].resonance_count}, 分數={selected[0].priority_score})"
    )

    # 3b. 分層來源挑選驗證
    tier0_sources = select_active_rss_sources(tier_mode="tier0")
    all_tier_sources = select_active_rss_sources(tier_mode="all")
    wed_sources = select_active_rss_sources(
        tier_mode="auto", current=datetime(2026, 12, 23, 10, 5, tzinfo=TW_TZ)
    )
    assert len(tier0_sources) == 12 and len(all_tier_sources) == len(NEWS_SOURCES)
    assert all(s["name"] != "行政院院會" for s in wed_sources), "非週四不應抓取行政院院會 (914KB)"
    print(f"  [PASS] 分層來源挑選通過（Tier0={len(tier0_sources)} 站 / All={len(all_tier_sources)} 站 / 非週四排除行政院院會）")

    # 4. Batch Gemini 精簡結構化 JSON 解析驗證
    BatchNewsResponse = _build_news_schemas()
    sample_json = json.dumps(
        {
            "items": [
                {
                    "index": 0,
                    "skip": False,
                    "title": "輝達 GB200 放量帶動台廠 AI 伺服器鏈關注",
                    "content": "北美雲端大廠持續推動 GB200 機櫃部署，伺服器代工與散熱族群維持高度關注。",
                    "tw_impact": "歷史連動顯示鴻海 (2317.TW) 與廣達 (2382.TW) 出貨節奏高度受 CSP 資本支出牽動。",
                    "importance": 4,
                    "sentiment": "bullish",
                    "sentiment_score": 0.72,
                    "stock_codes": ["2317", "2382", "NVDA"],
                    "theme_tags": ["AI伺服器", "先進封裝"],
                    "category": "industry",
                    "source_name": "鉅亨網",
                    "slug": "2026-12-22-gb200-tw-ai-servers",
                }
            ]
        },
        ensure_ascii=False,
    )
    parsed = BatchNewsResponse.model_validate_json(sample_json)
    assert len(parsed.items) == 1
    item0 = parsed.items[0]
    assert item0.stock_codes == ["2317", "2382", "NVDA"]
    assert item0.sentiment_score == 0.72
    assert "AI伺服器" in item0.theme_tags
    merged_tags = _merge_structured_tags(item0, selected[0])
    assert "2317" in merged_tags and "AI伺服器" in merged_tags
    print("  [PASS] Batch 精簡結構化 JSON Schema 解析通過（含 stock_codes / theme_tags / sentiment_score 自動合併 tags）")

    # 5. 429 限流與超時模擬降級驗證（含 call_gemini_with_fallback 實測 + 規則式萃取 + pending_ai）
    from unittest.mock import MagicMock, patch
    import config as cfg

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = [
        RuntimeError("429 RESOURCE_EXCEEDED: Quota exceeded"),
        TimeoutError("request timed out"),
        RuntimeError("DEADLINE_EXCEEDED"),
        RuntimeError("429 RESOURCE_EXCEEDED: Quota exceeded"),
        RuntimeError("429 RESOURCE_EXCEEDED: Quota exceeded"),
    ]
    with patch.object(cfg, "get_gemini_client", return_value=mock_client), patch.dict(
        "os.environ", {"GEMINI_API_KEY": "test-dummy-key"}
    ):
        fb_result = cfg.call_gemini_with_fallback(
            prompt="test",
            schema=BatchNewsResponse,
            model_chain=["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
            retry_wait_seconds=0,
            timeout_seconds=5,
            logger=logger,
        )
    assert fb_result is None, "模擬全模型鏈 429/超時後應回傳 None"

    with patch(__name__ + ".call_gemini_with_fallback", return_value=None):
        rw_res = rewrite_batch_with_gemini(selected, existing_titles=[])
    assert rw_res is None, "模擬 429 後應回傳 None 觸發降級"

    fallback_rows = build_rule_based_fallback_rows(selected)
    assert len(fallback_rows) == 2
    assert all(r["ai_status"] == "pending_ai" for r in fallback_rows)
    assert "2317" in fallback_rows[0]["tags"] and "2382" in fallback_rows[0]["tags"]
    assert "NVDA" in fallback_rows[0]["tags"] or "AI伺服器" in fallback_rows[0]["tags"]
    assert -1.0 <= fallback_rows[0]["sentiment_score"] <= 1.0
    print(
        f"  [PASS] 429/超時模擬降級通過：已寫入 ai_status=pending_ai，規則萃取標籤={fallback_rows[0]['tags']}，情緒分數={fallback_rows[0]['sentiment_score']}"
    )

    # 6. 確認 config._is_timeout_error 與 _is_rate_limit_error
    assert cfg._is_rate_limit_error(RuntimeError("429 RESOURCE_EXCEEDED"))
    assert cfg._is_timeout_error(TimeoutError("request timed out"))
    assert cfg._is_timeout_error(RuntimeError("DEADLINE_EXCEEDED"))
    print("  [PASS] 429 與 Timeout 例外偵測函式驗證通過")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="抓取四大情報層（政府政策、台灣財經媒體、國際連動、官方重訊與處置股）並批次改寫寫入 Supabase"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="本機測試雙層去重、Batch JSON 解析、429 模擬降級與輪流配額挑選（不呼叫 Gemini、不寫入 Supabase）",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="搭配 --dry-run 使用，略過外部 RSS 請求僅執行離線自我檢查",
    )
    parser.add_argument(
        "--tier",
        choices=["auto", "all", "tier0"],
        default="auto",
        help="來源分層抓取模式（auto=依時段分層，all=全量 44 站，tier0=僅高頻 12 站）",
    )
    parser.add_argument(
        "--backfill-pending",
        action="store_true",
        help="僅執行 pending_ai 待補跑快訊之輕量回填（最多 1 次 Gemini Batch 呼叫）",
    )
    args = parser.parse_args()

    if args.backfill_pending:
        supabase = get_supabase_client()
        backfill_pending_ai(supabase, limit=8)
        return 0

    if args.dry_run and args.offline:
        run_local_self_checks()
        return 0

    current = now_tw()
    logger.info("開始執行四大情報層併發即時快訊抓取（tier=%s）...", args.tier)
    rss_items, rss_stats, rss_metrics = fetch_rss_layers(
        tier_mode=args.tier,
        use_http_cache=not args.dry_run,
    )
    if should_fetch_mops(args.tier, current):
        mops_items, mops_stats = fetch_mops_items()
    else:
        mops_items, mops_stats = [], []
        logger.info("非重訊高頻時段，本輪略過 TWSE/TPEx MOPS 抓取。")
    if should_fetch_punish(args.tier, current):
        punish_items, punish_stat = fetch_twse_punish_item()
    else:
        punish_items, punish_stat = [], SourceStat("官方重訊與處置", "證交所處置股", 0, 0, "skipped_window")

    all_stats = rss_stats + mops_stats + [punish_stat]
    all_candidates = mops_items + punish_items + rss_items

    if args.dry_run:
        dedup_stats: dict[str, int] = {}
        balanced = select_balanced_candidates(
            all_candidates,
            existing_hashes=set(),
            limit=MAX_CANDIDATES_FOR_AI,
            dedup_stats=dedup_stats,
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
            f"\n=== [DRY-RUN] fetch_news.py Phase 1 效能優化實測（tier={args.tier}｜送 AI 上限 {MAX_CANDIDATES_FOR_AI} / 上傳上限 {MAX_UPLOAD_PER_RUN}）==="
        )
        print(
            f"RSS 併發耗時：{rss_metrics['elapsed_sec']}s | 啟用來源：{rss_metrics['active_sources']}/{rss_metrics['total_sources']} 站 | "
            f"下載流量：{rss_metrics['total_bytes'] / 1024:.1f} KB | HTTP 304：{rss_metrics['http_304']}"
        )
        print(
            f"合計預過濾候選：{len(all_candidates)} 則 -> L1 Hash去重：{dedup_stats.get('layer1_hash_dupes', 0)} 則"
            f" / L2 相似度去重：{dedup_stats.get('layer2_sim_dupes', 0)} 則 -> 本地預打分 Top：{len(balanced)} 則"
        )
        print(
            f"【TPM 煞車實測】單次 Batch Prompt 字元數：{total_chars} 字元（預估 ~{est_tokens} Tokens）"
        )
        print(
            f"【RPM 控制實測】本次預計呼叫 Gemini API 次數：{api_calls} 次 | 模型鏈：{NEWS_MODEL_CHAIN}"
        )
        for idx, item in enumerate(balanced, start=1):
            print(
                f"  {idx:02d}. [分={item.priority_score:4.1f}|共鳴={item.resonance_count}] "
                f"[{item.layer}/{item.source_name}] {item.published_at[11:16]} | {item.title[:60]}"
            )
        run_local_self_checks()
        return 0

    supabase = get_supabase_client()
    existing_hashes, recent_titles = fetch_existing_hashes_and_recent_titles(
        supabase, all_candidates
    )
    dedup_stats = {}
    unprocessed = select_balanced_candidates(
        all_candidates,
        existing_hashes=existing_hashes,
        existing_titles=recent_titles,
        limit=MAX_CANDIDATES_FOR_AI,
        dedup_stats=dedup_stats,
    )
    logger.info(
        "雙層去重結果：原始候選=%d｜L1 Hash重複=%d｜L2 相似度重複=%d｜待送 AI=%d",
        len(all_candidates),
        dedup_stats.get("layer1_hash_dupes", 0),
        dedup_stats.get("layer2_sim_dupes", 0),
        len(unprocessed),
    )

    if not unprocessed:
        logger.info("無未處理的新快訊，順便嘗試輕量補跑 pending_ai 佇列（最多 1 次 Gemini 呼叫）。")
        backfill_pending_ai(supabase, limit=8)
        return 0

    rewritten_items = rewrite_batch_with_gemini(unprocessed, recent_titles)

    if rewritten_items is None:
        logger.warning(
            "Gemini 模型鏈全數限流或超時，啟動本地規則式降級寫入備援（標記 ai_status=pending_ai，最多 %d 則）...",
            MAX_UPLOAD_PER_RUN,
        )
        fallback_rows = build_rule_based_fallback_rows(unprocessed)[:MAX_UPLOAD_PER_RUN]
        if not fallback_rows:
            logger.warning("降級備援無可寫入之繁體中文條目，結束本次執行。")
            return 0
        written_fb = _safe_upsert_flash_news(
            supabase, fallback_rows, ignore_duplicates=True
        )
        logger.info(
            "已透過規則降級寫入 %d 則快訊至 flash_news（ai_status=pending_ai）。",
            written_fb,
        )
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

        clean_tags = _merge_structured_tags(rw, raw)

        final_category = "mops" if raw.hint_category == "mops" else rw.category
        if raw.layer == "政府政策":
            final_category = "macro"

        final_source = (rw.source_name or raw.source_name).strip() or raw.source_name
        summary_body = (rw.content.strip() or raw.summary).strip()

        rows_to_insert.append(
            {
                "hash_id": raw.hash_id,
                "published_at": raw.published_at,
                "title": enforce_compliance_text(rw.title.strip()),
                "content": enforce_compliance_text(summary_body),
                "tw_impact": enforce_compliance_text(rw.tw_impact.strip()),
                "importance": importance,
                "sentiment": rw.sentiment,
                "sentiment_score": round(max(-1.0, min(1.0, float(rw.sentiment_score))), 2),
                "tags": clean_tags,
                "category": final_category,
                "source_name": final_source,
                "source_url": raw.source_url,
                "slug": slug_value,
                "ai_status": "completed",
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
        written_count = _safe_upsert_flash_news(
            supabase, rows_to_insert, ignore_duplicates=True
        )
    except Exception as exc:
        logger.warning("整批寫入 flash_news 發生異常，改採逐筆寫入隔離異常列: %s", exc)
        written_count = 0
        for row in rows_to_insert:
            try:
                _safe_upsert_flash_news(supabase, [row], ignore_duplicates=True)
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
