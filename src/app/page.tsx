import { HomeTerminal } from "@/components/HomeTerminal";
import { JsonLd } from "@/components/JsonLd";
import { getCurrentTaiwanDateKey } from "@/lib/formatters";
import {
  getDailyReports,
  getEconomicEvents,
  getFlashNews,
} from "@/lib/queries";
import {
  absoluteUrl,
  PUBLISHER_JSON_LD,
  SITE_DESCRIPTION,
  SITE_NAME,
} from "@/lib/site";
import { isSupabaseConfigured } from "@/lib/supabase";

// AGENTS.md 2.0：首頁使用 ISR (revalidate = 60)，確保搜尋與 AI 爬蟲直接讀取完整 HTML
export const revalidate = 60;

export default async function HomePage() {
  const [newsList, events, reports] = await Promise.all([
    getFlashNews({ limit: 80 }),
    getEconomicEvents({ dateRange: "all" }),
    getDailyReports(4),
  ]);
  const todayKey = getCurrentTaiwanDateKey(0);
  const latestNews = newsList.slice(0, 10);

  const websiteJsonLd = {
    "@context": "https://schema.org",
    "@type": "WebSite",
    name: SITE_NAME,
    alternateName: "TW-Jin10 台股版金十數據",
    url: absoluteUrl("/"),
    description: SITE_DESCRIPTION,
    inLanguage: "zh-TW",
    publisher: {
      ...PUBLISHER_JSON_LD,
      knowsAbout: [
        "台灣股市",
        "台美半導體供應鏈",
        "AI 伺服器產業鏈",
        "美國聯準會利率與 CPI",
        "美股關鍵科技股財報",
      ],
    },
  };

  // 僅使用畫面上可見的快訊欄位（標題、本文、發佈時間、獨立頁網址）
  const liveBlogJsonLd = {
    "@context": "https://schema.org",
    "@type": "LiveBlogPosting",
    headline: `${SITE_NAME} 7×24 台美連動即時財經快訊`,
    description: SITE_DESCRIPTION,
    url: absoluteUrl("/"),
    inLanguage: "zh-TW",
    publisher: PUBLISHER_JSON_LD,
    ...(latestNews.length > 0
      ? {
          coverageStartTime: latestNews[latestNews.length - 1].published_at,
          dateModified: latestNews[0].published_at,
        }
      : {}),
    liveBlogUpdate: latestNews.map((item) => ({
      "@type": "BlogPosting",
      headline: item.title,
      articleBody: item.content,
      datePublished: item.published_at,
      inLanguage: "zh-TW",
      ...(item.slug ? { url: absoluteUrl(`/news/${item.slug}`) } : {}),
    })),
  };

  return (
    <>
      <JsonLd data={[websiteJsonLd, liveBlogJsonLd]} />
      <HomeTerminal
        initialNews={newsList}
        events={events}
        reports={reports}
        todayKey={todayKey}
        isConfigured={isSupabaseConfigured}
      />
    </>
  );
}
