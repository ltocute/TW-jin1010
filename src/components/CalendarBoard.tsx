"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  CalendarDays,
  Filter,
  Flame,
  Globe2,
  Info,
  Star,
} from "lucide-react";
import { AdSlot } from "@/components/AdSlot";
import { CountdownTimer } from "@/components/CountdownTimer";
import { COMPLIANCE_DISCLAIMER } from "@/data/mock-data";
import {
  formatTaiwanDateLabel,
  formatTaiwanTime,
  getTaiwanDateKey,
  isInCurrentTaiwanWeek,
} from "@/lib/formatters";
import type { EconomicEvent, EventImpactLabel } from "@/types/database";

interface CalendarBoardProps {
  events: EconomicEvent[];
  isConfigured: boolean;
  dateKeys: {
    yesterdayKey: string;
    todayKey: string;
    tomorrowKey: string;
    referenceNowMs: number;
  };
}

type DateRangeKey = "yesterday" | "today" | "tomorrow" | "week";
type RegionFilterKey = "ALL" | "US" | "TW";

const DATE_TABS: { key: DateRangeKey; label: string }[] = [
  { key: "yesterday", label: "昨日" },
  { key: "today", label: "今日" },
  { key: "tomorrow", label: "明日" },
  { key: "week", label: "本週" },
];

const REGION_TABS: { key: RegionFilterKey; label: string }[] = [
  { key: "ALL", label: "全部地區" },
  { key: "US", label: "美國 (US)" },
  { key: "TW", label: "台灣 (TW)" },
];

const COUNTRY_DISPLAY: Record<string, { name: string; badgeClass: string }> = {
  US: {
    name: "US 美國",
    badgeClass: "bg-blue-50 text-blue-700 ring-blue-200",
  },
  TW: {
    name: "TW 台灣",
    badgeClass: "bg-slate-100 text-[#0F172A] ring-slate-300",
  },
  JP: {
    name: "JP 日本",
    badgeClass: "bg-rose-50 text-rose-700 ring-rose-200",
  },
  CN: {
    name: "CN 中國",
    badgeClass: "bg-amber-50 text-amber-800 ring-amber-200",
  },
};

function renderImpactBadge(label: EventImpactLabel) {
  switch (label) {
    case "bullish_tw":
      return (
        <span className="inline-flex items-center rounded-md bg-red-50 px-2.5 py-1 text-xs font-bold text-[#DC2626] ring-1 ring-red-200">
          利多台股
        </span>
      );
    case "bearish_tw":
      return (
        <span className="inline-flex items-center rounded-md bg-green-50 px-2.5 py-1 text-xs font-bold text-[#16A34A] ring-1 ring-green-200">
          利空台股
        </span>
      );
    case "neutral":
      return (
        <span className="inline-flex items-center rounded-md bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-700 ring-1 ring-slate-200">
          符合預期
        </span>
      );
    default:
      return (
        <span className="inline-flex items-center rounded-md bg-amber-50 px-2.5 py-1 text-xs font-semibold text-amber-700 ring-1 ring-amber-200">
          待公佈
        </span>
      );
  }
}

export function CalendarBoard({
  events,
  isConfigured,
  dateKeys,
}: CalendarBoardProps) {
  const [dateRange, setDateRange] = useState<DateRangeKey>("week");
  const [region, setRegion] = useState<RegionFilterKey>("ALL");
  const [onlyThreeStars, setOnlyThreeStars] = useState(false);

  const { yesterdayKey, todayKey, tomorrowKey, referenceNowMs } = dateKeys;

  const dateCounts = useMemo(() => {
    let yesterday = 0;
    let today = 0;
    let tomorrow = 0;
    let week = 0;

    for (const ev of events) {
      const key = getTaiwanDateKey(ev.event_time);
      if (key === yesterdayKey) yesterday++;
      if (key === todayKey) today++;
      if (key === tomorrowKey) tomorrow++;
      if (isInCurrentTaiwanWeek(ev.event_time, referenceNowMs)) week++;
    }
    return { yesterday, today, tomorrow, week };
  }, [events, yesterdayKey, todayKey, tomorrowKey, referenceNowMs]);

  const filteredEvents = useMemo(() => {
    return events.filter((ev) => {
      const evDateKey = getTaiwanDateKey(ev.event_time);

      if (dateRange === "yesterday" && evDateKey !== yesterdayKey) return false;
      if (dateRange === "today" && evDateKey !== todayKey) return false;
      if (dateRange === "tomorrow" && evDateKey !== tomorrowKey) return false;
      if (
        dateRange === "week" &&
        !isInCurrentTaiwanWeek(ev.event_time, referenceNowMs)
      )
        return false;

      if (region !== "ALL" && ev.country !== region) return false;
      if (onlyThreeStars && ev.importance < 3) return false;

      return true;
    });
  }, [
    events,
    dateRange,
    region,
    onlyThreeStars,
    yesterdayKey,
    todayKey,
    tomorrowKey,
    referenceNowMs,
  ]);

  return (
    <div className="mx-auto max-w-7xl px-3 py-6 sm:px-6">
      {/* Page Title & Breadcrumb */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <Link
            href="/"
            className="inline-flex items-center gap-1 text-xs font-semibold text-slate-500 transition hover:text-[#0F172A]"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            返回 7×24 即時快訊首頁
          </Link>
          <div className="mt-2 flex items-center gap-2.5">
            <CalendarDays className="h-6 w-6 text-[#DC2626]" />
            <h1 className="text-xl font-extrabold tracking-tight text-[#0F172A] sm:text-2xl">
              台美財經日曆
            </h1>
          </div>
          <p className="mt-1 text-xs text-slate-600 sm:text-sm">
            統整牽動台股夜盤、半導體權值與新台幣匯率之關鍵總經數據（前值／預期／公佈值對比），全數換算為台灣時間
            (UTC+8)。
          </p>
        </div>

        <div className="inline-flex items-center gap-2 self-start rounded-lg border border-slate-200 bg-[#F8FAFC] px-3 py-1.5 text-xs text-slate-600 sm:self-auto">
          <span className="font-semibold text-[#DC2626]">紅＝利多台股</span>
          <span className="text-slate-300">|</span>
          <span className="font-semibold text-[#16A34A]">綠＝利空台股</span>
        </div>
      </div>

      {/* 三維度篩選控制列：日期切換 / 地區篩選 / 只看 3 星重點 */}
      <div className="mt-5 rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          {/* 1. 日期切換 (昨日 / 今日 / 明日 / 本週) */}
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 inline-flex items-center gap-1 text-xs font-semibold text-slate-500">
              <Filter className="h-3.5 w-3.5" />
              日期：
            </span>
            {DATE_TABS.map((tab) => {
              const active = dateRange === tab.key;
              const count = dateCounts[tab.key];
              return (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setDateRange(tab.key)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition ${
                    active
                      ? "bg-[#0F172A] text-white shadow-2xs"
                      : "bg-slate-100 text-slate-600 hover:bg-slate-200 hover:text-[#0F172A]"
                  }`}
                >
                  <span>{tab.label}</span>
                  <span
                    className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                      active
                        ? "bg-white/20 text-white"
                        : "bg-white text-slate-500"
                    }`}
                  >
                    {count}
                  </span>
                </button>
              );
            })}
          </div>

          {/* 2. 地區篩選 + 3. 只看 3 星重點 Toggle */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-1.5">
              <span className="mr-1 inline-flex items-center gap-1 text-xs font-semibold text-slate-500">
                <Globe2 className="h-3.5 w-3.5" />
                地區：
              </span>
              {REGION_TABS.map((tab) => {
                const active = region === tab.key;
                return (
                  <button
                    key={tab.key}
                    type="button"
                    onClick={() => setRegion(tab.key)}
                    className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                      active
                        ? "bg-slate-800 text-white"
                        : "bg-slate-100 text-slate-600 hover:bg-slate-200 hover:text-[#0F172A]"
                    }`}
                  >
                    {tab.label}
                  </button>
                );
              })}
            </div>

            <button
              type="button"
              role="switch"
              aria-checked={onlyThreeStars}
              onClick={() => setOnlyThreeStars((prev) => !prev)}
              className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-bold transition ${
                onlyThreeStars
                  ? "border-[#DC2626] bg-red-50 text-[#DC2626]"
                  : "border-slate-200 bg-[#F8FAFC] text-slate-700 hover:border-red-200 hover:text-[#DC2626]"
              }`}
            >
              <Flame
                className={`h-3.5 w-3.5 ${
                  onlyThreeStars
                    ? "fill-[#DC2626] text-[#DC2626]"
                    : "text-[#DC2626]"
                }`}
              />
              <span>只看 3 星重點</span>
              <span
                className={`inline-flex h-4 w-7 items-center rounded-full p-0.5 transition ${
                  onlyThreeStars ? "bg-[#DC2626]" : "bg-slate-300"
                }`}
              >
                <span
                  className={`h-3 w-3 rounded-full bg-white transition-transform ${
                    onlyThreeStars ? "translate-x-3" : "translate-x-0"
                  }`}
                />
              </span>
            </button>
          </div>
        </div>
      </div>

      {/* 財經日曆表格 (Desktop 完整表格 / Mobile 響應式卡片列) */}
      <div className="mt-5 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs">
        {events.length === 0 ? (
          <div className="p-12 text-center">
            <p className="text-sm font-bold text-[#0F172A]">
              {isConfigured
                ? "資料庫目前尚無台美財經日曆事件"
                : "尚未設定 Supabase 連線環境變數"}
            </p>
            <p className="mx-auto mt-1.5 max-w-md text-xs leading-relaxed text-slate-500">
              {isConfigured
                ? "請執行 scripts/seed_supabase.py 匯入台美總經日曆事件，或等待自動化管線同步資料。"
                : "請先設定 .env.local 中的 NEXT_PUBLIC_SUPABASE_URL 與 NEXT_PUBLIC_SUPABASE_ANON_KEY。"}
            </p>
          </div>
        ) : filteredEvents.length === 0 ? (
          <div className="p-12 text-center">
            <p className="text-sm font-bold text-[#0F172A]">
              所選區間與篩選條件下暫無財經日曆事件
            </p>
            <p className="mt-1 text-xs text-slate-500">
              請嘗試切換至「本週」、選擇「全部地區」或關閉「只看 3 星重點」
            </p>
            <button
              type="button"
              onClick={() => {
                setDateRange("week");
                setRegion("ALL");
                setOnlyThreeStars(false);
              }}
              className="mt-4 rounded-lg bg-[#0F172A] px-4 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
            >
              顯示本週全部事件
            </button>
          </div>
        ) : (
          <>
            {/* Desktop Table (md 以上顯示) */}
            <div className="hidden overflow-x-auto md:block">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr className="border-b border-slate-200 bg-[#F8FAFC] text-xs font-bold text-slate-600">
                    <th className="px-4 py-3 whitespace-nowrap">
                      台灣時間 (UTC+8)
                    </th>
                    <th className="px-3 py-3 whitespace-nowrap">國別</th>
                    <th className="px-3 py-3 whitespace-nowrap">重要度</th>
                    <th className="px-4 py-3">事件名稱與台股連動意義</th>
                    <th className="px-3 py-3 text-right whitespace-nowrap">
                      前值
                    </th>
                    <th className="px-3 py-3 text-right whitespace-nowrap">
                      預期值
                    </th>
                    <th className="px-3 py-3 text-right whitespace-nowrap">
                      公佈值
                    </th>
                    <th className="px-4 py-3 text-center whitespace-nowrap">
                      對台股影響
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 text-sm">
                  {filteredEvents.map((ev) => {
                    const isThreeStar = ev.importance === 3;
                    const isPending = ev.actual_val === null;
                    const countryInfo = COUNTRY_DISPLAY[ev.country] ?? {
                      name: ev.country,
                      badgeClass: "bg-slate-100 text-slate-700 ring-slate-200",
                    };

                    return (
                      <tr
                        key={ev.id}
                        className={`transition hover:bg-slate-50/80 ${
                          isThreeStar ? "bg-red-50/20" : ""
                        }`}
                      >
                        {/* 台灣時間 */}
                        <td className="px-4 py-3.5 align-top whitespace-nowrap">
                          <div className="font-mono text-xs text-slate-500 tabular-nums">
                            {formatTaiwanDateLabel(ev.event_time)}
                          </div>
                          <div
                            className={`mt-0.5 font-mono text-sm tabular-nums ${
                              isThreeStar
                                ? "font-extrabold text-[#DC2626]"
                                : "font-bold text-[#0F172A]"
                            }`}
                          >
                            {formatTaiwanTime(ev.event_time)}
                          </div>
                        </td>

                        {/* 國別 */}
                        <td className="px-3 py-3.5 align-top whitespace-nowrap">
                          <span
                            className={`inline-flex rounded-md px-2 py-0.5 text-xs font-bold ring-1 ${countryInfo.badgeClass}`}
                          >
                            {countryInfo.name}
                          </span>
                        </td>

                        {/* 星等 */}
                        <td className="px-3 py-3.5 align-top whitespace-nowrap">
                          <div
                            className="inline-flex items-center gap-0.5"
                            aria-label={`重要度 ${ev.importance} 顆星`}
                          >
                            {Array.from({ length: 3 }).map((_, idx) => (
                              <Star
                                key={idx}
                                className={`h-3.5 w-3.5 ${
                                  idx < ev.importance
                                    ? isThreeStar
                                      ? "fill-[#DC2626] text-[#DC2626]"
                                      : "fill-amber-400 text-amber-400"
                                    : "text-slate-200"
                                }`}
                              />
                            ))}
                          </div>
                        </td>

                        {/* 事件名稱 + 24h 內 3 星倒數計時 + 台股連動註解 */}
                        <td className="px-4 py-3.5 align-top">
                          <div className="flex flex-wrap items-center gap-2">
                            <span
                              className={
                                isThreeStar
                                  ? "font-extrabold text-[#0F172A]"
                                  : "font-semibold text-[#0F172A]"
                              }
                            >
                              {ev.title}
                            </span>
                            {/* 距離公佈 24 小時內的 3 星事件顯示即時倒數計時 */}
                            {isThreeStar && isPending ? (
                              <CountdownTimer
                                targetIso={ev.event_time}
                                onlyWithin24Hours
                                compact
                              />
                            ) : null}
                          </div>
                          {ev.tw_note ? (
                            <p className="mt-1 flex items-start gap-1 text-xs leading-relaxed text-slate-600">
                              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" />
                              <span>{ev.tw_note}</span>
                            </p>
                          ) : null}
                        </td>

                        {/* 前值 */}
                        <td className="px-3 py-3.5 text-right align-top font-mono text-sm font-medium text-slate-600 tabular-nums whitespace-nowrap">
                          {ev.previous_val ?? "--"}
                        </td>

                        {/* 預期值 */}
                        <td className="px-3 py-3.5 text-right align-top font-mono text-sm font-medium text-slate-600 tabular-nums whitespace-nowrap">
                          {ev.forecast_val ?? "--"}
                        </td>

                        {/* 公佈值 */}
                        <td className="px-3 py-3.5 text-right align-top font-mono text-sm font-extrabold tabular-nums whitespace-nowrap">
                          {ev.actual_val ? (
                            <span
                              className={
                                ev.impact_label === "bullish_tw"
                                  ? "text-[#DC2626]"
                                  : ev.impact_label === "bearish_tw"
                                    ? "text-[#16A34A]"
                                    : "text-[#0F172A]"
                              }
                            >
                              {ev.actual_val}
                            </span>
                          ) : (
                            <span className="text-xs font-medium text-slate-400">
                              待公佈
                            </span>
                          )}
                        </td>

                        {/* 對台股影響徽章 */}
                        <td className="px-4 py-3.5 text-center align-top whitespace-nowrap">
                          {renderImpactBadge(ev.impact_label)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Mobile Cards (390px 行動裝置零水平捲軸高密度卡片) */}
            <div className="divide-y divide-slate-200 md:hidden">
              {filteredEvents.map((ev) => {
                const isThreeStar = ev.importance === 3;
                const isPending = ev.actual_val === null;
                const countryInfo = COUNTRY_DISPLAY[ev.country] ?? {
                  name: ev.country,
                  badgeClass: "bg-slate-100 text-slate-700 ring-slate-200",
                };

                return (
                  <div
                    key={ev.id}
                    className={`p-4 ${
                      isThreeStar
                        ? "border-l-4 border-l-[#DC2626] bg-red-50/20"
                        : ""
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-xs font-bold text-[#0F172A] tabular-nums">
                          {formatTaiwanDateLabel(ev.event_time)}{" "}
                          {formatTaiwanTime(ev.event_time)}
                        </span>
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-bold ring-1 ${countryInfo.badgeClass}`}
                        >
                          {countryInfo.name}
                        </span>
                      </div>

                      <div className="flex items-center gap-1.5">
                        <div className="inline-flex items-center gap-0.5">
                          {Array.from({ length: 3 }).map((_, idx) => (
                            <Star
                              key={idx}
                              className={`h-3 w-3 ${
                                idx < ev.importance
                                  ? isThreeStar
                                    ? "fill-[#DC2626] text-[#DC2626]"
                                    : "fill-amber-400 text-amber-400"
                                  : "text-slate-200"
                              }`}
                            />
                          ))}
                        </div>
                        {renderImpactBadge(ev.impact_label)}
                      </div>
                    </div>

                    <h2
                      className={`mt-2 text-sm ${
                        isThreeStar
                          ? "font-extrabold text-[#0F172A]"
                          : "font-bold text-[#0F172A]"
                      }`}
                    >
                      {ev.title}
                    </h2>

                    {isThreeStar && isPending ? (
                      <div className="mt-1.5">
                        <CountdownTimer
                          targetIso={ev.event_time}
                          onlyWithin24Hours
                          compact
                        />
                      </div>
                    ) : null}

                    <div className="mt-2.5 grid grid-cols-3 gap-2 rounded-lg bg-[#F8FAFC] p-2.5 text-center ring-1 ring-slate-200/80">
                      <div>
                        <span className="block text-[10px] text-slate-400">
                          前值
                        </span>
                        <span className="font-mono text-xs font-semibold text-slate-700 tabular-nums">
                          {ev.previous_val ?? "--"}
                        </span>
                      </div>
                      <div>
                        <span className="block text-[10px] text-slate-400">
                          預期值
                        </span>
                        <span className="font-mono text-xs font-semibold text-slate-700 tabular-nums">
                          {ev.forecast_val ?? "--"}
                        </span>
                      </div>
                      <div>
                        <span className="block text-[10px] text-slate-400">
                          公佈值
                        </span>
                        <span
                          className={`font-mono text-xs font-extrabold tabular-nums ${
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
                        </span>
                      </div>
                    </div>

                    {ev.tw_note ? (
                      <p className="mt-2 text-xs leading-relaxed text-slate-600">
                        {ev.tw_note}
                      </p>
                    ) : null}
                  </div>
                );
              })}
            </div>
          </>
        )}

        {/* 日曆底部免責聲明 */}
        <div className="border-t border-slate-200 bg-[#F8FAFC] px-4 py-2.5 text-[11px] text-slate-500">
          {COMPLIANCE_DISCLAIMER}
        </div>
      </div>

      {/* Zero CLS 預留廣告位 */}
      <div className="mt-5">
        <AdSlot slotId="calendar-footer-infeed" format="in-feed" />
      </div>
    </div>
  );
}
