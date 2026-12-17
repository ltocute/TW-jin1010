#!/usr/bin/env python3
"""
台股版金十數據 (TW-Jin10) — 即時財經快訊抓取與 Gemini 2.5 Flash 批次改寫管線
- 抓取國際財經 RSS（CNBC / Yahoo Finance / Investing.com）與台灣財經 RSS
- 同時抓取上市 (TWSE t187ap04_L) 與上櫃 (TPEx mopsfin_t187ap04_O) 每日重大訊息，
  經由統一欄位轉接器與「兩段式降噪過濾」後納入去重與 Gemini 批次改寫流程
- 以 sha256(source_url + title) 去重，過濾 Supabase 已存在紀錄，每次最多處理 15 則
- 嚴格遵守台灣《證券投資信託及顧問法》合規護欄，寫入 flash_news（ignore_duplicates=True）
- 支援 --dry-run 參數進行本機抓取與過濾測試（不呼叫 Gemini、不寫入 Supabase）
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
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
    TW_BLUE_CHIP_CODES,
    TW_TZ,
    configure_logging,
    enforce_compliance_text,
    fetch_tw_mops_announcements,
    get_gemini_client,
    get_supabase_client,
    now_tw,
    safe_http_get,
    slugify_ascii,
)

logger = configure_logging("fetch_news")

MAX_ITEMS_PER_RUN = 15

# 免費國際與台灣財經 RSS 清單
RSS_SOURCES: list[dict[str, str]] = [
    {
        "name": "CNBC Finance",
        "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664",
        "hint_category": "us_market",
    },
    {
        "name": "CNBC Tech",
        "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=19854910",
        "hint_category": "us_market",
    },
    {
        "name": "Yahoo Finance",
        "url": "https://finance.yahoo.com/news/rssindex",
        "hint_category": "us_market",
    },
    {
        "name": "Investing.com Stock Market",
        "url": "https://www.investing.com/rss/news_25.rss",
        "hint_category": "macro",
    },
    {
        "name": "Yahoo 奇摩股市",
        "url": "https://tw.stock.yahoo.com/rss?category=tw-market",
        "hint_category": "tw_stock",
    },
    {
        "name": "經濟日報證券",
        "url": "https://money.udn.com/rssfeed/news/1001/5591/5607?ch=money",
        "hint_category": "tw_stock",
    },
]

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
    stock_code: str | None = None
    market: str | None = None


def _build_news_schemas():
    from pydantic import BaseModel, Field

    class RewrittenNewsItem(BaseModel):
        index: int = Field(description="對應輸入清單中的原始 index 編號")
        title: str = Field(description="繁體中文精簡快訊標題（35字以內）")
        content: str = Field(description="1~3句金十風格高密度財經快訊本體")
        tw_impact: str = Field(
            description="一句話白話說明對台股族群、權值股或供應鏈的客觀連動影響（嚴禁帶單）"
        )
        importance: int = Field(
            ge=1,
            le=5,
            description="1~5整數；美股權值暴漲暴跌、聯準會、台積電重大消息才給4~5",
        )
        sentiment: Literal["bullish", "bearish", "neutral"] = Field(
            description="對台股相關族群或大盤之客觀方向：bullish / bearish / neutral"
        )
        tags: list[str] = Field(
            default_factory=list,
            description="2~5個標準化台股4碼代號或關鍵字陣列，例如 ['2330', '費半', 'AI伺服器']",
        )
        category: Literal["us_market", "tw_stock", "macro", "mops", "industry"] = Field(
            description="分類：us_market / tw_stock / macro / mops / industry"
        )
        slug: Optional[str] = Field(
            default=None,
            description="僅 importance >= 4 時產出英文 SEO slug（格式 YYYY-MM-DD-short-keyword），其餘一律回傳 null",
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


def fetch_rss_items() -> list[RawNewsItem]:
    if feedparser is None:
        logger.warning("未安裝 feedparser，略過 RSS 抓取（請執行 pip install -r scripts/requirements.txt）。")
        return []
    items: list[RawNewsItem] = []
    for src in RSS_SOURCES:
        resp = safe_http_get(src["url"], logger=logger)
        if resp is None:
            continue

        try:
            feed = feedparser.parse(resp.content)
            entries = feed.entries[:8]
            for entry in entries:
                title = str(entry.get("title", "")).strip()
                link = str(entry.get("link", "")).strip()
                summary = str(
                    entry.get("summary") or entry.get("description") or ""
                ).strip()
                if not title or not link:
                    continue

                items.append(
                    RawNewsItem(
                        hash_id=make_hash_id(link, title),
                        title=title,
                        summary=summary[:400],
                        source_name=src["name"],
                        source_url=link,
                        published_at=parse_rss_published(entry),
                        hint_category=src["hint_category"],
                    )
                )
            logger.info("RSS 抓取完成 [%s]: 取得 %d 則", src["name"], len(entries))
        except Exception as exc:
            logger.warning("解析 RSS 失敗 [%s]: %s", src["name"], exc)

    return items


def fetch_mops_items() -> tuple[list[RawNewsItem], dict[str, int]]:
    """
    透過上市 (TWSE) + 上櫃 (TPEx) 轉接器抓取重訊，並執行兩段式降噪過濾：
      1. 排除例行行政黑名單主旨
      2. 保留 TW_BLUE_CHIP_CODES 權值股或命中高波動關鍵字之公告
    """
    announcements, raw_counts = fetch_tw_mops_announcements(logger)
    scored: list[tuple[int, dict[str, str]]] = []
    blacklisted_count = 0

    for ann in announcements:
        subject = ann["subject"]
        code = ann["code"]

        # 第一段：排除例行雜訊
        if any(bad in subject for bad in MOPS_BLACKLIST_KEYWORDS):
            blacklisted_count += 1
            continue

        # 第二段：保留權值股或高波動關鍵字
        is_blue_chip = code in TW_BLUE_CHIP_CODES
        hit_high_impact = any(
            kw.lower() in subject.lower() for kw in MOPS_HIGH_IMPACT_KEYWORDS
        )
        if not (is_blue_chip or hit_high_impact):
            continue

        score = (10 if is_blue_chip else 0) + (5 if hit_high_impact else 0)
        scored.append((score, ann))

    scored.sort(key=lambda x: (x[0], x[1]["published_at"]), reverse=True)

    items: list[RawNewsItem] = []
    for _, ann in scored[:15]:
        code = ann["code"]
        name = ann["name"]
        market = ann["market"]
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
                source_name=f"公開資訊觀測站 ({market})",
                source_url=source_url,
                published_at=ann["published_at"],
                hint_category="mops",
                stock_code=code,
                market=market,
            )
        )

    logger.info(
        "上市櫃重訊兩段式過濾完成：原始 TWSE=%d / TPEx=%d，排除黑名單=%d，保留高價值重訊=%d（納入候選池=%d）",
        raw_counts["TWSE"],
        raw_counts["TPEx"],
        blacklisted_count,
        len(scored),
        len(items),
    )
    return items, raw_counts


def filter_new_items(supabase, candidates: list[RawNewsItem]) -> list[RawNewsItem]:
    """記憶體去重 + 查詢 Supabase 過濾已存在 hash_id，取最新最多 MAX_ITEMS_PER_RUN 則"""
    unique_map: dict[str, RawNewsItem] = {}
    for item in candidates:
        if item.hash_id not in unique_map:
            unique_map[item.hash_id] = item

    all_hashes = list(unique_map.keys())
    if not all_hashes:
        return []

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

    unprocessed = [
        item for h, item in unique_map.items() if h not in existing_hashes
    ]
    unprocessed.sort(key=lambda x: x.published_at, reverse=True)
    return unprocessed[:MAX_ITEMS_PER_RUN]


def rewrite_batch_with_gemini(items: list[RawNewsItem]) -> list[Any]:
    """單次 Batch Prompt 呼叫 gemini-2.5-flash 搭配 Pydantic Structured Outputs"""
    from google.genai import types

    BatchNewsResponse = _build_news_schemas()
    client = get_gemini_client()
    today_str = now_tw().strftime("%Y-%m-%d")

    system_prompt = f"""你是台灣專業財經快訊終端「台股戰情 TW-Jin10」的資深編輯，負責將全球美股與台灣上市櫃重訊／財經新聞改寫為金十數據風格的極速快訊，並補上客觀的台股連動解讀。

{COMPLIANCE_SYSTEM_RULE}

【改寫與評分規則】
- 每一則輸入新聞都必須輸出對應相同 `index` 的改寫結果。
- `importance` 評分標準（1~5 整數）：
  - 5 星：聯準會利率決議、美國核心 CPI/PCE 重大意外、費半/輝達/台積電 ADR 劇烈波動（>3%）或台積電 (2330.TW) 重大資本支出／法說重訊。
  - 4 星：美股科技巨頭財報、台灣央行決策、重要外銷數據、大型權值股（如 2330/2317/2454/2382）關鍵自結／配息／併購／庫藏股重訊。
  - 1~3 星：一般盤況、單一產業常規動態或中小型股一般重訊。
- `slug` 規則：只有 `importance >= 4` 才產出簡短英文 SEO slug（格式 `{today_str}-short-english-keyword`，小寫英數與連字號），`importance <= 3` 一律回傳 `null`。
- `tags` 規則：2~5 個精準標籤；若輸入提供 `stock_code` 或涉及台股個股，務必放入 4 碼純數字代號（例如 `2330`、`2317`、`2382`、`2454`），並搭配美股代號或族群詞（例如 `NVDA`、`費半`、`AI伺服器`）。
"""

    payload = [
        {
            "index": idx,
            "source_name": item.source_name,
            "hint_category": item.hint_category,
            "stock_code": item.stock_code,
            "published_at": item.published_at,
            "title": item.title,
            "summary": item.summary,
        }
        for idx, item in enumerate(items)
    ]

    user_prompt = (
        f"請將以下 {len(payload)} 則新聞批次改寫為繁體中文金十風格快訊 JSON 陣列：\n"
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
        description="抓取台美財經 RSS 與上市櫃重訊並批次交由 Gemini 改寫寫入 Supabase"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="僅執行本機抓取、欄位轉接與兩段式降噪過濾測試（不呼叫 Gemini、不寫入 Supabase）",
    )
    args = parser.parse_args()

    logger.info("開始抓取國際／台灣財經 RSS 與上市櫃 OpenAPI 重訊...")
    mops_items, mops_raw_counts = fetch_mops_items()
    rss_items = fetch_rss_items()
    candidates = mops_items + rss_items
    logger.info("共收集 %d 則候選新聞（上市櫃重訊 %d 則、RSS %d 則）。", len(candidates), len(mops_items), len(rss_items))

    if args.dry_run:
        twse_filtered = sum(1 for x in mops_items if x.market == "TWSE")
        tpex_filtered = sum(1 for x in mops_items if x.market == "TPEx")
        print("\n=== [DRY-RUN] fetch_news.py 抓取與降噪過濾摘要 ===")
        print(
            f"原始重訊筆數：TWSE 上市 = {mops_raw_counts['TWSE']} 筆 | TPEx 上櫃 = {mops_raw_counts['TPEx']} 筆"
        )
        print(
            f"過濾後保留重訊：TWSE = {twse_filtered} 筆 | TPEx = {tpex_filtered} 筆 | RSS = {len(rss_items)} 筆"
        )
        for sample in mops_items[:5]:
            print(
                f"  - [{sample.market}][{sample.stock_code}] {sample.published_at} | {sample.title[:70]}"
            )
        return 0

    supabase = get_supabase_client()
    unprocessed = filter_new_items(supabase, candidates)
    if not unprocessed:
        logger.info("無未處理的新快訊，結束執行（0 次 Gemini 呼叫）。")
        return 0

    logger.info(
        "共 %d 則未處理新快訊，以單次 Batch Prompt 送交 %s 改寫...",
        len(unprocessed),
        GEMINI_MODEL,
    )
    rewritten_items = rewrite_batch_with_gemini(unprocessed)

    today_str = now_tw().strftime("%Y-%m-%d")
    rows_to_insert: list[dict] = []
    used_slugs: set[str] = set()

    for rw in rewritten_items:
        if rw.index < 0 or rw.index >= len(unprocessed):
            continue
        raw = unprocessed[rw.index]
        importance = max(1, min(5, int(rw.importance)))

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
        # 重訊強制標記 category = 'mops' 且 tags 必含標準化股票代號（如 '2330'）
        final_category = "mops" if raw.hint_category == "mops" else rw.category
        if raw.stock_code and raw.stock_code not in clean_tags:
            clean_tags.insert(0, raw.stock_code)
        clean_tags = clean_tags[:6]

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
                "source_name": raw.source_name,
                "source_url": raw.source_url,
                "slug": slug_value,
            }
        )

    if not rows_to_insert:
        logger.warning("Gemini 未回傳可寫入之改寫結果。")
        return 0

    supabase.table("flash_news").upsert(
        rows_to_insert,
        on_conflict="hash_id",
        ignore_duplicates=True,
    ).execute()
    logger.info(
        "已成功寫入 %d 則即時快訊至 Supabase flash_news（含 %d 則 4★ 以上標紅重點）。",
        len(rows_to_insert),
        sum(1 for r in rows_to_insert if r["importance"] >= 4),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
