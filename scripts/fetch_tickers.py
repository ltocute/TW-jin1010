#!/usr/bin/env python3
"""
台股版金十數據 (TW-Jin10) — 頂部台美連動指標抓取腳本
使用 yfinance 抓取 6 個關鍵台美連動標的最新報價與漲跌幅，並 upsert 至 Supabase market_tickers。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any

import yfinance as yf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import configure_logging, get_supabase_client, now_tw

logger = configure_logging("fetch_tickers")

TICKER_TARGETS: list[tuple[str, str]] = [
    ("^TWII", "加權指數"),
    ("TSM", "台積電 ADR"),
    ("^SOX", "費城半導體"),
    ("NVDA", "輝達 NVDA"),
    ("^VIX", "VIX 恐慌指數"),
    ("TWD=X", "美元兌台幣"),
]


def fetch_single_ticker(symbol: str, name: str) -> dict[str, Any] | None:
    """抓取單一標的最新價與日漲跌幅，失敗時僅記錄 warning 回傳 None"""
    try:
        ticker = yf.Ticker(symbol)
        hist = ticker.history(period="5d", auto_adjust=False)

        price: float | None = None
        prev_close: float | None = None

        if hist is not None and not hist.empty and "Close" in hist.columns:
            valid_closes = [
                float(val)
                for val in hist["Close"].dropna().tolist()
                if not math.isnan(float(val))
            ]
            if len(valid_closes) >= 2:
                price = valid_closes[-1]
                prev_close = valid_closes[-2]
            elif len(valid_closes) == 1:
                price = valid_closes[-1]

        # 若 history 不足兩日，嘗試以 fast_info 補齊昨收價
        if price is None or prev_close is None:
            fast_info = getattr(ticker, "fast_info", None)
            if fast_info is not None:
                last_p = fast_info.get("lastPrice") or fast_info.get("regularMarketPrice")
                prev_p = fast_info.get("previousClose") or fast_info.get(
                    "regularMarketPreviousClose"
                )
                if price is None and last_p is not None:
                    price = float(last_p)
                if prev_close is None and prev_p is not None:
                    prev_close = float(prev_p)

        if price is None:
            logger.warning("標的 %s (%s) 無法取得最新報價，略過。", symbol, name)
            return None

        change_pct = 0.0
        if prev_close and prev_close != 0:
            change_pct = ((price - prev_close) / prev_close) * 100.0

        decimals = 3 if symbol == "TWD=X" else 2
        row = {
            "symbol": symbol,
            "name": name,
            "price": round(price, decimals),
            "change_pct": round(change_pct, 2),
            "updated_at": now_tw().isoformat(timespec="seconds"),
        }
        logger.info(
            "抓取成功 %-6s (%s): 價格=%s, 漲跌幅=%+.2f%%",
            symbol,
            name,
            row["price"],
            row["change_pct"],
        )
        return row
    except Exception as exc:
        logger.warning("抓取標的 %s (%s) 失敗（略過不中斷）: %s", symbol, name, exc)
        return None


def main() -> int:
    logger.info("開始抓取 %d 項台美連動指標...", len(TICKER_TARGETS))
    rows: list[dict[str, Any]] = []

    for symbol, name in TICKER_TARGETS:
        row = fetch_single_ticker(symbol, name)
        if row is not None:
            rows.append(row)

    if not rows:
        logger.warning("本次未成功抓取任何指標資料，結束執行。")
        return 0

    supabase = get_supabase_client()
    supabase.table("market_tickers").upsert(rows, on_conflict="symbol").execute()
    logger.info("已成功 upsert %d 筆即時指標至 Supabase market_tickers。", len(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
