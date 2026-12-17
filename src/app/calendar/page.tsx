import type { Metadata } from "next";
import { CalendarBoard } from "@/components/CalendarBoard";
import { JsonLd } from "@/components/JsonLd";
import {
  getCurrentTaiwanDateKey,
  isInCurrentTaiwanWeek,
} from "@/lib/formatters";
import { getEconomicEvents } from "@/lib/queries";
import { absoluteUrl } from "@/lib/site";
import { isSupabaseConfigured } from "@/lib/supabase";

export const revalidate = 60;

const PAGE_TITLE = "台美財經日曆｜美國 CPI、FOMC、非農與台股法說會前值預期公佈值";
const PAGE_DESCRIPTION =
  "即時整理美國 CPI、FOMC 利率決議、初領失業金、核心 PCE 與台灣央行、外銷訂單、上市櫃法說會等重點財經日曆，換算台灣時間 UTC+8 並標註對台股影響。";

export const metadata: Metadata = {
  title: PAGE_TITLE,
  description: PAGE_DESCRIPTION,
  alternates: { canonical: "/calendar" },
  openGraph: {
    type: "website",
    locale: "zh_TW",
    url: "/calendar",
    title: PAGE_TITLE,
    description: PAGE_DESCRIPTION,
  },
  twitter: {
    card: "summary_large_image",
    title: PAGE_TITLE,
    description: PAGE_DESCRIPTION,
  },
};

export default async function CalendarPage() {
  const events = await getEconomicEvents({ dateRange: "all" });
  const nowMs = Date.now();
  const dateKeys = {
    yesterdayKey: getCurrentTaiwanDateKey(-1, nowMs),
    todayKey: getCurrentTaiwanDateKey(0, nowMs),
    tomorrowKey: getCurrentTaiwanDateKey(1, nowMs),
    referenceNowMs: nowMs,
  };

  // 當週 3 顆星重要事件 -> Event Schema（欄位皆對應日曆表格可見內容）
  const weeklyKeyEvents = events.filter(
    (ev) => ev.importance === 3 && isInCurrentTaiwanWeek(ev.event_time, nowMs)
  );

  const eventsJsonLd = weeklyKeyEvents.map((ev) => ({
    "@context": "https://schema.org",
    "@type": "Event",
    name: ev.title,
    startDate: ev.event_time,
    eventAttendanceMode: "https://schema.org/OnlineEventAttendanceMode",
    eventStatus: "https://schema.org/EventScheduled",
    ...(ev.tw_note ? { description: ev.tw_note } : {}),
    location: {
      "@type": "VirtualLocation",
      url: absoluteUrl("/calendar"),
    },
  }));

  return (
    <>
      {eventsJsonLd.length > 0 ? <JsonLd data={eventsJsonLd} /> : null}
      <CalendarBoard
        events={events}
        isConfigured={isSupabaseConfigured}
        dateKeys={dateKeys}
      />
    </>
  );
}
