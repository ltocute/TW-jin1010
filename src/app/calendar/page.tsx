import type { Metadata } from "next";
import { CalendarBoard } from "@/components/CalendarBoard";
import { JsonLd } from "@/components/JsonLd";
import {
  getCurrentTaiwanDateKey,
  isInCurrentTaiwanWeek,
} from "@/lib/formatters";
import { getEconomicEvents } from "@/lib/queries";
import { absoluteUrl, PUBLISHER_JSON_LD } from "@/lib/site";
import { isSupabaseConfigured } from "@/lib/supabase";

export const revalidate = 60;

const PAGE_TITLE = "台美日財經日曆｜美國 CPI、FOMC、央行利率與美股科技股財報";
const PAGE_DESCRIPTION =
  "即時整理美國 CPI、FOMC 利率決議、初領失業金、台灣央行、日本央行與美股關鍵科技股財報等重點財經日曆，換算台灣時間 UTC+8 並標註對台股影響。";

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

  const datasetJsonLd = {
    "@context": "https://schema.org",
    "@type": "Dataset",
    name: PAGE_TITLE,
    description: PAGE_DESCRIPTION,
    url: absoluteUrl("/calendar"),
    inLanguage: "zh-TW",
    creator: PUBLISHER_JSON_LD,
    variableMeasured: ["前值", "預期值", "公佈值", "美股季度 Non-GAAP EPS", "央行利率決議"],
  };

  const breadcrumbJsonLd = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [
      {
        "@type": "ListItem",
        position: 1,
        name: "首頁",
        item: absoluteUrl("/"),
      },
      {
        "@type": "ListItem",
        position: 2,
        name: "台美日財經日曆",
        item: absoluteUrl("/calendar"),
      },
    ],
  };

  return (
    <>
      <JsonLd data={[datasetJsonLd, breadcrumbJsonLd, ...eventsJsonLd]} />
      <CalendarBoard
        events={events}
        isConfigured={isSupabaseConfigured}
        dateKeys={dateKeys}
      />
    </>
  );
}
