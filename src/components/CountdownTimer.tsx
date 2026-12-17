"use client";

import { useEffect, useState } from "react";
import { Clock } from "lucide-react";

interface CountdownTimerProps {
  targetIso: string;
  onlyWithin24Hours?: boolean;
  compact?: boolean;
}

function formatRemaining(diffMs: number): string {
  const totalSeconds = Math.max(0, Math.floor(diffMs / 1000));
  const hours = String(Math.floor(totalSeconds / 3600)).padStart(2, "0");
  const minutes = String(Math.floor((totalSeconds % 3600) / 60)).padStart(2, "0");
  const seconds = String(totalSeconds % 60).padStart(2, "0");
  return `${hours}:${minutes}:${seconds}`;
}

export function CountdownTimer({
  targetIso,
  onlyWithin24Hours = false,
  compact = false,
}: CountdownTimerProps) {
  const [remainingMs, setRemainingMs] = useState<number | null>(null);

  useEffect(() => {
    const targetMs = new Date(targetIso).getTime();

    const update = () => {
      setRemainingMs(targetMs - Date.now());
    };

    update();
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, [targetIso]);

  // SSR / 初次 Hydration 前維持穩定骨架高度，避免 Hydration Mismatch 與跳動
  if (remainingMs === null) {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-0.5 font-mono text-xs font-medium text-slate-500">
        <Clock className="h-3 w-3" />
        --:--:--
      </span>
    );
  }

  if (remainingMs <= 0) {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-amber-50 px-2 py-0.5 text-xs font-semibold text-amber-700 ring-1 ring-amber-200">
        即將公佈 / 更新中
      </span>
    );
  }

  if (onlyWithin24Hours && remainingMs > 24 * 60 * 60 * 1000) {
    return null;
  }

  const formatted = formatRemaining(remainingMs);

  if (compact) {
    return (
      <span
        title="距離數據公佈倒數計時"
        className="inline-flex items-center gap-1 rounded-md bg-red-50 px-2 py-0.5 font-mono text-xs font-bold text-[#DC2626] ring-1 ring-red-200"
      >
        <Clock className="h-3 w-3 shrink-0" />
        {formatted}
      </span>
    );
  }

  return (
    <div className="inline-flex items-center gap-1.5 rounded-lg bg-red-50 px-2.5 py-1 font-mono text-sm font-bold text-[#DC2626] ring-1 ring-red-200">
      <Clock className="h-3.5 w-3.5 shrink-0 animate-pulse" />
      <span>倒數 {formatted}</span>
    </div>
  );
}
