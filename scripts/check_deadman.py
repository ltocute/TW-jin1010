#!/usr/bin/env python3
"""
TW-jin1010 (台股戰情 TW-Jin10) — 盤中失聯告警 (Dead-Man's Switch)
功能：
  1. 僅在台灣時間 (UTC+8) 週一至週五 09:00–13:30 之間執行監控（可用 --force-check 強制檢查）。
  2. 透過 Supabase REST API 查詢 flash_news 最新寫入時間（優先 created_at，若欄位尚未建立則自動降級為 published_at）。
  3. 若距離最新一筆資料超過 threshold（預設 15 分鐘），立即透過環境變數設定之 Webhook 發出告警：
     - Discord：`DISCORD_WEBHOOK_URL`
     - Telegram：`TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`
     - LINE Messaging API：`LINE_CHANNEL_ACCESS_TOKEN` + `LINE_USER_ID`
     - 通用 Webhook：`ALERT_WEBHOOK_URL`（自動辨識 Discord 或發送 {content, text} JSON）
  4. 支援 `--dry-run` 與 `--simulate-stale-minutes` 本機驗證告警邏輯（不實際發送外部請求）。
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, time as dt_time
from pathlib import Path
from typing import Any

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import TW_TZ, configure_logging, now_tw

logger = configure_logging("check_deadman")

TRADING_START = dt_time(9, 0)
TRADING_END = dt_time(13, 30)
DEFAULT_THRESHOLD_MINUTES = 15


def is_tw_trading_hours(dt: datetime) -> bool:
    """判斷是否位於台灣時間週一至週五 09:00–13:30 盤中時段"""
    local_dt = dt.astimezone(TW_TZ)
    if local_dt.weekday() > 4:  # 5=Sat, 6=Sun
        return False
    return TRADING_START <= local_dt.time() <= TRADING_END


def _parse_iso_dt(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TW_TZ)
        return dt.astimezone(TW_TZ)
    except Exception:
        return None


def fetch_latest_news_timestamp() -> tuple[datetime | None, str, str]:
    """
    透過 Supabase PostgREST 查詢 flash_news 最新一筆寫入時間（免安裝 supabase-py 亦可運作）。
    回傳 (latest_dt, checked_column, title_snippet)
    """
    url = (
        os.environ.get("NEXT_PUBLIC_SUPABASE_URL")
        or os.environ.get("SUPABASE_URL")
        or ""
    ).strip().rstrip("/")
    api_key = (
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("NEXT_PUBLIC_SUPABASE_ANON_KEY")
        or ""
    ).strip()

    if not url or not api_key:
        raise RuntimeError(
            "缺少 Supabase 連線環境變數（NEXT_PUBLIC_SUPABASE_URL 與 SUPABASE_SERVICE_ROLE_KEY / ANON_KEY）。"
        )

    headers = {
        "apikey": api_key,
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }

    # 優先使用 created_at（精準代表資料寫入時間），若尚未套用 add_ai_status.sql 則降級用 published_at
    for col in ("created_at", "published_at"):
        endpoint = f"{url}/rest/v1/flash_news"
        params = {
            "select": f"{col},title",
            "order": f"{col}.desc.nullslast",
            "limit": "1",
        }
        resp = requests.get(endpoint, headers=headers, params=params, timeout=10)
        if resp.status_code == 400 and col == "created_at":
            logger.info("flash_news 尚未建立 created_at 欄位，自動降級檢查 published_at。")
            continue
        resp.raise_for_status()
        rows = resp.json() or []
        if not rows:
            return None, col, "(資料表為空)"
        row = rows[0]
        raw_ts = row.get(col)
        title = str(row.get("title") or "").strip()[:50]
        if raw_ts:
            parsed = _parse_iso_dt(str(raw_ts))
            if parsed is not None:
                return parsed, col, title
        if col == "created_at":
            continue
        return None, col, title

    return None, "published_at", ""


def build_alert_message(
    *,
    now_dt: datetime,
    latest_dt: datetime | None,
    stale_minutes: float | None,
    threshold_minutes: int,
    checked_col: str,
    last_title: str,
) -> str:
    now_str = now_dt.astimezone(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")
    if latest_dt is None or stale_minutes is None:
        return (
            f"🚨【TW-Jin10 盤中失聯告警】\n"
            f"檢查時間 (UTC+8)：{now_str}\n"
            f"狀態：查無 flash_news 近期寫入紀錄（欄位：{checked_col}）\n"
            f"請立即檢查 GitHub Actions (sync-news.yml)、Cloudflare Worker 排程與 Gemini / Supabase 狀態。"
        )
    latest_str = latest_dt.astimezone(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")
    return (
        f"🚨【TW-Jin10 盤中失聯告警】\n"
        f"檢查時間 (UTC+8)：{now_str}\n"
        f"最新入庫 ({checked_col})：{latest_str}（已停滯 {stale_minutes:.1f} 分鐘，門檻 {threshold_minutes} 分鐘）\n"
        f"最新標題：{last_title}\n"
        f"請立即檢查 GitHub Actions (sync-news.yml)、Cloudflare Worker 觸發與 Gemini / Supabase 連線。"
    )


def send_alerts(message: str, *, dry_run: bool = False) -> list[dict[str, Any]]:
    """依環境變數自動派送 Discord / Telegram / LINE Messaging API / 通用 Webhook"""
    results: list[dict[str, Any]] = []

    discord_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    generic_url = os.environ.get("ALERT_WEBHOOK_URL", "").strip()
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    line_token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    line_user_id = os.environ.get("LINE_USER_ID", "").strip()

    def _dispatch(channel: str, url: str, json_payload: dict[str, Any], headers: dict[str, str] | None = None) -> None:
        if dry_run:
            logger.info("[DRY-RUN 告警模擬] 通道=%s | 目標=%s | 內容長度=%d 字", channel, url[:48], len(message))
            results.append({"channel": channel, "ok": True, "dry_run": True})
            return
        try:
            resp = requests.post(url, json=json_payload, headers=headers or {}, timeout=10)
            ok = 200 <= resp.status_code < 300
            if not ok:
                logger.error("告警發送失敗 [%s] HTTP %d: %s", channel, resp.status_code, resp.text[:200])
            else:
                logger.info("告警發送成功 [%s] HTTP %d", channel, resp.status_code)
            results.append({"channel": channel, "ok": ok, "status": resp.status_code})
        except requests.RequestException as exc:
            logger.error("告警發送例外 [%s]: %s", channel, exc)
            results.append({"channel": channel, "ok": False, "error": str(exc)})

    if discord_url:
        _dispatch("discord", discord_url, {"content": message})

    if generic_url and generic_url != discord_url:
        _dispatch("webhook", generic_url, {"content": message, "text": message})

    if tg_token and tg_chat_id:
        tg_url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        _dispatch("telegram", tg_url, {"chat_id": tg_chat_id, "text": message})

    if line_token and line_user_id:
        line_url = "https://api.line.me/v2/bot/message/push"
        _dispatch(
            "line",
            line_url,
            {"to": line_user_id, "messages": [{"type": "text", "text": message[:4900]}]},
            headers={"Authorization": f"Bearer {line_token}", "Content-Type": "application/json"},
        )

    if not results:
        logger.warning(
            "已觸發失聯告警，但尚未設定任何通知環境變數（DISCORD_WEBHOOK_URL / TELEGRAM_BOT_TOKEN+TELEGRAM_CHAT_ID / LINE_CHANNEL_ACCESS_TOKEN+LINE_USER_ID / ALERT_WEBHOOK_URL）。"
        )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(
        description="TW-Jin10 盤中失聯告警監控（台灣時間週一至五 09:00–13:30，超過門檻無新資料即發 Webhook）"
    )
    parser.add_argument(
        "--threshold-minutes",
        type=int,
        default=DEFAULT_THRESHOLD_MINUTES,
        help=f"允許停滯分鐘數上限（預設 {DEFAULT_THRESHOLD_MINUTES}）",
    )
    parser.add_argument(
        "--force-check",
        action="store_true",
        help="忽略交易時段限制，強制執行檢查（測試用）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="僅模擬檢查與告警訊息，不實際呼叫外部 Webhook",
    )
    parser.add_argument(
        "--simulate-stale-minutes",
        type=float,
        default=None,
        help="搭配 --dry-run 使用，模擬資料庫停滯指定分鐘數以驗證告警觸發邏輯",
    )
    args = parser.parse_args()

    current = now_tw()
    if not args.force_check and args.simulate_stale_minutes is None:
        if not is_tw_trading_hours(current):
            logger.info(
                "目前台灣時間 %s 非週一至週五 09:00–13:30 盤中監控時段，略過失聯檢查。",
                current.strftime("%Y-%m-%d %H:%M:%S"),
            )
            return 0

    if args.simulate_stale_minutes is not None:
        from datetime import timedelta

        stale_minutes = float(args.simulate_stale_minutes)
        latest_dt = current - timedelta(minutes=stale_minutes)
        checked_col = "created_at(simulated)"
        last_title = "模擬快訊：台積電 (2330.TW) 盤中測試訊息"
    else:
        latest_dt, checked_col, last_title = fetch_latest_news_timestamp()
        stale_minutes = (
            (current - latest_dt).total_seconds() / 60.0 if latest_dt is not None else None
        )

    is_stale = stale_minutes is None or stale_minutes > args.threshold_minutes
    if not is_stale:
        logger.info(
            "盤中寫入監控正常：最新資料距今 %.1f 分鐘（<= %d 分鐘，欄位：%s）。",
            stale_minutes,
            args.threshold_minutes,
            checked_col,
        )
        return 0

    msg = build_alert_message(
        now_dt=current,
        latest_dt=latest_dt,
        stale_minutes=stale_minutes,
        threshold_minutes=args.threshold_minutes,
        checked_col=checked_col,
        last_title=last_title,
    )
    logger.warning("觸發盤中失聯告警！\n%s", msg)
    send_alerts(msg, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
