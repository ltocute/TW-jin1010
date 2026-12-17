"use client";

import Link from "next/link";
import { ArrowRight, CalendarClock, CheckCircle2, Star } from "lucide-react";
import { CountdownTimer } from "@/components/CountdownTimer";
import {
  formatTaiwanDateTime,
  formatTaiwanTime,
  getTaiwanDateKey,
} from "@/lib/formatters";
import type { EconomicEvent, EventImpactLabel } from "@/types/database";

interface TodayCalendarCardProps {
  events: EconomicEvent[];
  todayKey: string;
}

const COUNTRY_BADGE: Record<string, { label: string; style: string }> = {
  US: {
    label: "US 美國",
    style: "bg-blue-50 text-blue-700 ring-blue-200",
  },
  TW: {
    label: "TW 台灣",
    style: "bg-slate-100 text-[#0F172A] ring-slate-300",
  },
  JP: {
    label: "JP 日本",
    style: "bg-rose-50 text-rose-700 ring-rose-200",
  },
  CN: {
    label: "CN 中國",
    style: "bg-amber-50 text-amber-800 ring-amber-200",
  },
};

function renderImpactBadge(label: EventImpactLabel) {
  switch (label) {
    case "bullish_tw":
      return (
        <span className="inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-bold bg-red-50 text-[#DC2626] ring-1 ring-red-200">
          利多台股
        </span>
      );
    case "bearish_tw":
      return (
        <span className="inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-bold bg-green-50 text-[#16A34A] ring-1 ring-green-200">
          利空台股
        </span>
      );
    case "neutral":
      return (
        <span className="inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-semibold bg-slate-100 text-slate-700 ring-1 ring-slate-200">
          符合預期
        </span>
      );
    default:
      return (
        <span className="inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-medium bg-amber-50 text-amber-700 ring-1 ring-amber-200">
          待公佈
        </span>
      );
  }
}

export function TodayCalendarCard({
  events,
  todayKey,
}: TodayCalendarCardProps) {

  // 今日所有事件
  const todayEvents = events.filter(
    (ev) => getTaiwanDateKey(ev.event_time) === todayKey
  );

  // 今日已公佈數據
  const publishedToday = todayEvents.filter((ev) => ev.actual_val !== null);

  // 下一場即將公佈的重點事件（優先找尚未公佈且 importance >= 3 的事件；若無則取下一場未公佈事件）
  const pendingEvents = events.filter((ev) => ev.actual_val === null);
  const nextHighlightEvent =
    pendingEvents.find((ev) => ev.importance === 3) ?? pendingEvents[0] ?? null;

  return (
    <section
      aria-label="今日重要財經日曆"
      className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs"
    >
      {/* Card Header */}
      <div className="flex items-center justify-between border-b border-slate-200 bg-[#F8FAFC] px-4 py-3">
        <div className="flex items-center gap-2">
          <CalendarClock className="h-4 w-4 text-[#DC2626]" />
          <h2 className="text-sm font-bold text-[#0F172A]">
            今日重要財經日曆
          </h2>
        </div>
        <span className="font-mono text-xs text-slate-500">{todayKey}</span>
      </div>

      <div className="space-y-4 p-4">
        {/* 下一場即將公佈重點事件倒數計時 */}
        {nextHighlightEvent ? (
          <div className="rounded-lg border border-red-200/80 bg-red-50/40 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-[11px] font-bold tracking-wide text-[#DC2626] uppercase">
                下一場重點數據倒數
              </span>
              <CountdownTimer targetIso={nextHighlightEvent.event_time} compact />
            </div>

            <div className="mt-2 flex items-center gap-1.5">
              <span
                className={`rounded px-1.5 py-0.5 text-[10px] font-bold ring-1 ${
                  COUNTRY_BADGE[nextHighlightEvent.country]?.style ??
                  "bg-slate-100 text-slate-700 ring-slate-200"
                }`}
              >
                {COUNTRY_BADGE[nextHighlightEvent.country]?.label ??
                  nextHighlightEvent.country}
              </span>
              <span className="font-mono text-xs font-semibold text-slate-600 tabular-nums">
                {formatTaiwanDateTime(nextHighlightEvent.event_time)}
              </span>
              <div
                className="ml-auto flex items-center gap-0.5"
                aria-label={`重要度 ${nextHighlightEvent.importance} 顆星`}
              >
                {Array.from({ length: 3 }).map((_, idx) => (
                  <Star
                    key={idx}
                    className={`h-3 w-3 ${
                      idx < nextHighlightEvent.importance
                        ? "fill-[#DC2626] text-[#DC2626]"
                        : "text-slate-300"
                    }`}
                  />
                ))}
              </div>
            </div>

            <p className="mt-1.5 text-sm font-bold text-[#0F172A]">
              {nextHighlightEvent.title}
            </p>

            <div className="mt-2.5 grid grid-cols-3 gap-2 rounded-md bg-white/90 px-2.5 py-1.5 text-center ring-1 ring-red-100">
              <div>
                <span className="block text-[10px] text-slate-400">前值</span>
                <span className="font-mono text-xs font-semibold text-slate-700 tabular-nums">
                  {nextHighlightEvent.previous_val ?? "--"}
                </span>
              </div>
              <div>
                <span className="block text-[10px] text-slate-400">預期</span>
                <span className="font-mono text-xs font-semibold text-slate-700 tabular-nums">
                  {nextHighlightEvent.forecast_val ?? "--"}
                </span>
              </div>
              <div>
                <span className="block text-[10px] text-slate-400">公佈值</span>
                <span className="font-mono text-xs font-bold text-[#DC2626]">
                  待公佈
                </span>
              </div>
            </div>
          </div>
        ) : null}

        {/* 今日已公佈數據列表 */}
        <div>
          <div className="mb-2 flex items-center justify-between">
            <span className="inline-flex items-center gap-1 text-xs font-bold text-slate-700">
              <CheckCircle2 className="h-3.5 w-3.5 text-slate-500" />
              今日已公佈與排程數據 ({todayEvents.length})
            </span>
          </div>

          <div className="divide-y divide-slate-100">
            {todayEvents.length === 0 && publishedToday.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-200 bg-[#F8FAFC] px-3 py-5 text-center text-xs text-slate-500">
                今日暫無已排程的台美財經日曆事件
              </div>
            ) : (
              (todayEvents.length > 0 ? todayEvents : publishedToday).map(
                (ev) => {
                  const isThreeStar = ev.importance === 3;
                  return (
                    <div key={ev.id} className="py-2.5 first:pt-1 last:pb-1">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <span className="font-mono text-xs font-semibold text-slate-500 tabular-nums">
                            {formatTaiwanTime(ev.event_time)}
                          </span>
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ring-1 ${
                              COUNTRY_BADGE[ev.country]?.style ??
                              "bg-slate-100 text-slate-700 ring-slate-200"
                            }`}
                          >
                            {ev.country}
                          </span>
                          {isThreeStar ? (
                            <span className="rounded bg-red-50 px-1 py-0.5 text-[10px] font-bold text-[#DC2626]">
                              3★重點
                            </span>
                          ) : null}
                        </div>
                        {renderImpactBadge(ev.impact_label)}
                      </div>

                      <p
                        className={`mt-1 text-xs leading-snug ${
                          isThreeStar
                            ? "font-bold text-[#0F172A]"
                            : "font-medium text-slate-700"
                        }`}
                      >
                        {ev.title}
                      </p>

                      <div className="mt-1.5 flex items-center justify-between rounded bg-[#F8FAFC] px-2.5 py-1 text-[11px] text-slate-600">
                        <span>
                          前值{" "}
                          <strong className="font-mono text-slate-800 tabular-nums">
                            {ev.previous_val ?? "--"}
                          </strong>
                        </span>
                        <span>
                          預期{" "}
                          <strong className="font-mono text-slate-800 tabular-nums">
                            {ev.forecast_val ?? "--"}
                          </strong>
                        </span>
                        <span>
                          公佈{" "}
                          <strong
                            className={`font-mono tabular-nums ${
                              ev.actual_val
                                ? ev.impact_label === "bullish_tw"
                                  ? "text-[#DC2626]"
                                  : ev.impact_label === "bearish_tw"
                                    ? "text-[#16A34A]"
                                    : "text-[#0F172A]"
                                : "text-slate-400"
                            }`}
                          >
                            {ev.actual_val ?? "待公佈"}
                          </strong>
                        </span>
                      </div>
                    </div>
                  );
                }
              )
            )}
          </div>
        </div>
      </div>

      {/* Footer Link to /calendar */}
      <div className="border-t border-slate-200 bg-[#F8FAFC] px-4 py-2.5">
        <Link
          href="/calendar"
          className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-white px-3 py-2 text-xs font-bold text-[#0F172A] shadow-2xs ring-1 ring-slate-200 transition hover:bg-slate-900 hover:text-white hover:ring-slate-900"
        >
          <span>查看完整財經日曆</span>
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>
    </section>
  );
}
