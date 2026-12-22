"use client";

import { useEffect, useState } from "react";
import { formatTickerPrice } from "@/lib/formatters";
import { getBrowserSupabaseClient } from "@/lib/supabase-browser";
import type { MarketTicker } from "@/types/database";

const TICKER_DISPLAY_ORDER = ["^TWII", "TSM", "^SOX", "NVDA", "TWD=X", "^VIX"];

function sortTickers(list: MarketTicker[]): MarketTicker[] {
  return [...list].sort((a, b) => {
    const idxA = TICKER_DISPLAY_ORDER.indexOf(a.symbol);
    const idxB = TICKER_DISPLAY_ORDER.indexOf(b.symbol);
    return (idxA === -1 ? 999 : idxA) - (idxB === -1 ? 999 : idxB);
  });
}

interface TopTickerBarProps {
  tickers: MarketTicker[];
}

/**
 * 置頂台美連動關鍵指標列
 * 嚴格採用台股慣用色彩：紅漲 (#DC2626) / 綠跌 (#16A34A)
 * 透過 Supabase Realtime 直接更新單筆指標，避免觸發全頁 router.refresh()
 */
export function TopTickerBar({ tickers: initialTickers }: TopTickerBarProps) {
  const [tickers, setTickers] = useState<MarketTicker[]>(initialTickers);

  useEffect(() => {
    setTickers(initialTickers);
  }, [initialTickers]);

  useEffect(() => {
    const client = getBrowserSupabaseClient();
    if (!client) return;

    const channel = client
      .channel("tw-jin10-tickers-live")
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "market_tickers" },
        (payload) => {
          const row = payload.new as Partial<MarketTicker> | undefined;
          if (!row || !row.symbol) return;
          const updated: MarketTicker = {
            symbol: String(row.symbol),
            name: String(row.name ?? row.symbol),
            price: Number(row.price ?? 0),
            change_pct: Number(row.change_pct ?? 0),
            updated_at: String(row.updated_at ?? new Date().toISOString()),
          };
          setTickers((prev) => {
            const exists = prev.some((t) => t.symbol === updated.symbol);
            const next = exists
              ? prev.map((t) => (t.symbol === updated.symbol ? updated : t))
              : [...prev, updated];
            return sortTickers(next);
          });
        }
      )
      .subscribe();

    return () => {
      client.removeChannel(channel);
    };
  }, []);

  if (tickers.length === 0) {
    return (
      <div
        aria-label="台美即時連動關鍵指標"
        className="border-b border-slate-200 bg-[#F8FAFC]"
      >
        <div className="mx-auto flex min-h-[58px] max-w-7xl items-center justify-between px-3 py-2 text-xs text-slate-500 sm:px-6">
          <span>
            台美即時連動指標（加權指數、台積電 ADR、費半、NVDA、美元兌台幣、VIX）目前尚無資料，待資料庫同步後顯示。
          </span>
        </div>
      </div>
    );
  }

  return (
    <div
      aria-label="台美即時連動關鍵指標"
      className="border-b border-slate-200 bg-[#F8FAFC]"
    >
      <div className="mx-auto max-w-7xl px-3 sm:px-6">
        <div className="flex items-stretch gap-2 overflow-x-auto py-2 lg:grid lg:grid-cols-6 lg:overflow-visible">
          {tickers.map((ticker) => {
            const isUp = ticker.change_pct > 0;
            const isDown = ticker.change_pct < 0;

            const colorClass = isUp
              ? "text-[#DC2626]"
              : isDown
                ? "text-[#16A34A]"
                : "text-slate-600";

            const badgeBgClass = isUp
              ? "bg-red-50 text-[#DC2626] ring-red-200/80"
              : isDown
                ? "bg-green-50 text-[#16A34A] ring-green-200/80"
                : "bg-slate-100 text-slate-600 ring-slate-200";

            const arrow = isUp ? "▲" : isDown ? "▼" : "•";
            const sign = isUp ? "+" : "";

            return (
              <div
                key={ticker.symbol}
                className="flex min-w-[156px] shrink-0 flex-col justify-between rounded-lg border border-slate-200/90 bg-white px-3 py-2 shadow-2xs transition hover:border-slate-300 lg:min-w-0"
              >
                <div className="flex items-center justify-between gap-1.5">
                  <span className="truncate text-xs font-semibold text-[#0F172A]">
                    {ticker.name}
                  </span>
                  <span className="font-mono text-[10px] text-slate-400">
                    {ticker.symbol}
                  </span>
                </div>
                <div className="mt-1 flex items-baseline justify-between gap-2">
                  <span
                    className={`font-mono text-sm font-bold tracking-tight ${colorClass}`}
                  >
                    {formatTickerPrice(ticker.symbol, ticker.price)}
                  </span>
                  <span
                    className={`inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 font-mono text-[11px] font-semibold ring-1 ${badgeBgClass}`}
                  >
                    <span className="text-[9px]">{arrow}</span>
                    {sign}
                    {ticker.change_pct.toFixed(2)}%
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
