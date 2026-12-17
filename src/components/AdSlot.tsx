"use client";

import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";

export type AdSlotFormat = "in-feed" | "sidebar" | "anchor";

interface AdSlotProps {
  slotId: string;
  format: AdSlotFormat;
  /** AdSense 廣告單元數字 ID（未提供時依 format 讀取 NEXT_PUBLIC_ADSENSE_SLOT_* 環境變數） */
  adUnitId?: string;
  className?: string;
}

declare global {
  interface Window {
    adsbygoogle?: unknown[];
  }
}

// 以下皆為建置期常數，SSR 與 CSR 判斷結果一致，不會造成 Hydration Mismatch
const ADSENSE_CLIENT_ID = process.env.NEXT_PUBLIC_ADSENSE_CLIENT_ID?.trim() ?? "";
const HAS_ADSENSE = /^ca-pub-\d{10,20}$/.test(ADSENSE_CLIENT_ID);
const IS_DEV = process.env.NODE_ENV === "development";

const DEFAULT_UNIT_IDS: Record<AdSlotFormat, string | undefined> = {
  "in-feed": process.env.NEXT_PUBLIC_ADSENSE_SLOT_INFEED,
  sidebar: process.env.NEXT_PUBLIC_ADSENSE_SLOT_SIDEBAR,
  anchor: process.env.NEXT_PUBLIC_ADSENSE_SLOT_ANCHOR,
};

// Zero CLS：各版位固定最小高度
const MIN_HEIGHT_CLASS: Record<AdSlotFormat, string> = {
  "in-feed": "min-h-[120px]",
  sidebar: "min-h-[250px]",
  anchor: "min-h-[64px]",
};

const PLACEHOLDER_LABEL: Record<AdSlotFormat, string> = {
  "in-feed": "快訊流原生廣告預留位（每 8 則插入 · min-h-[120px]）",
  sidebar: "Sticky 側欄廣告預留位 300×250（min-h-[250px]）",
  anchor: "行動版錨定廣告預留位（min-h-[64px]）",
};

function AdsenseUnit({
  format,
  slotId,
  adUnitId,
}: {
  format: AdSlotFormat;
  slotId: string;
  adUnitId?: string;
}) {
  const insRef = useRef<HTMLModElement>(null);
  const unitId = adUnitId ?? DEFAULT_UNIT_IDS[format];

  useEffect(() => {
    const el = insRef.current;
    // 避免 React Strict Mode 或重複掛載造成重複 push
    if (!el || el.getAttribute("data-adsbygoogle-status")) return;
    try {
      (window.adsbygoogle = window.adsbygoogle || []).push({});
    } catch {
      // AdSense Script 尚未載入或遭阻擋時靜默略過
    }
  }, []);

  return (
    <ins
      ref={insRef}
      className={`adsbygoogle block w-full ${MIN_HEIGHT_CLASS[format]}`}
      style={{ display: "block" }}
      data-ad-client={ADSENSE_CLIENT_ID}
      {...(unitId ? { "data-ad-slot": unitId } : {})}
      data-ad-format={format === "in-feed" ? "fluid" : "auto"}
      data-full-width-responsive="true"
      data-slot-name={slotId}
    />
  );
}

/**
 * 統一 AdSense 廣告容器 (Zero CLS)
 * - 開發模式：顯示固定高度灰色預留框，方便檢查排版
 * - 正式環境且未設定 NEXT_PUBLIC_ADSENSE_CLIENT_ID：回傳 null（審核前不出現空白框）
 * - 正式環境且已設定：渲染標準 <ins className="adsbygoogle">，並保留 min-height
 */
export function AdSlot({ slotId, format, adUnitId, className = "" }: AdSlotProps) {
  const [dismissed, setDismissed] = useState(false);

  const showPlaceholder = IS_DEV && !HAS_ADSENSE;
  const showRealAd = HAS_ADSENSE;

  if (!showPlaceholder && !showRealAd) return null;

  const inner = showRealAd ? (
    <AdsenseUnit format={format} slotId={slotId} adUnitId={adUnitId} />
  ) : (
    <div
      className={`flex w-full flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-slate-100/70 px-4 py-3 text-center ${MIN_HEIGHT_CLASS[format]}`}
    >
      <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
        Ad Placeholder · Dev Only
      </span>
      <p className="mt-1.5 text-xs text-slate-500">{PLACEHOLDER_LABEL[format]}</p>
      <p className="mt-0.5 font-mono text-[11px] text-slate-400">slot: {slotId}</p>
    </div>
  );

  if (format === "anchor") {
    if (dismissed) return null;
    return (
      <div
        role="complementary"
        aria-label="行動版底部贊助版位"
        className={`fixed inset-x-0 bottom-0 z-40 border-t border-slate-200 bg-white/95 px-3 py-2 shadow-[0_-4px_12px_rgba(15,23,42,0.06)] backdrop-blur md:hidden ${className}`}
      >
        <div className="relative mx-auto max-w-lg pr-8">
          {inner}
          <button
            type="button"
            onClick={() => setDismissed(true)}
            aria-label="關閉底部廣告"
            className="absolute top-1/2 right-0 inline-flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-full border border-slate-200 bg-white text-slate-500 transition hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    );
  }

  return (
    <div
      role="complementary"
      aria-label={format === "sidebar" ? "側邊欄贊助版位" : "資訊流贊助版位"}
      className={`w-full ${format === "in-feed" ? "my-3" : ""} ${MIN_HEIGHT_CLASS[format]} ${className}`}
    >
      {inner}
    </div>
  );
}
