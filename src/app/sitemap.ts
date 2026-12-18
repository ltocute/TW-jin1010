import type { MetadataRoute } from "next";
import { getDailyReports, getFlashNews } from "@/lib/queries";
import { absoluteUrl } from "@/lib/site";
import { isTaiwanStockCode, POPULAR_STOCK_CODES, TAIWAN_STOCK_MAP } from "@/lib/stocks";

// 每 15 分鐘重新生成 Sitemap，加速 Google 與 AI 搜尋爬蟲收錄最新重點新聞與 6H 綜合報告
export const revalidate = 900;

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const now = new Date();

  const staticPages: MetadataRoute.Sitemap = [
    { url: absoluteUrl("/"), lastModified: now, changeFrequency: "always", priority: 1.0 },
    { url: absoluteUrl("/calendar"), lastModified: now, changeFrequency: "hourly", priority: 0.9 },
    { url: absoluteUrl("/about"), lastModified: now, changeFrequency: "monthly", priority: 0.3 },
    { url: absoluteUrl("/privacy"), lastModified: now, changeFrequency: "yearly", priority: 0.2 },
    { url: absoluteUrl("/disclaimer"), lastModified: now, changeFrequency: "yearly", priority: 0.2 },
  ];

  // 查詢函式內部已 try/catch，Supabase 未設定或連線失敗時回傳空陣列，不中斷 build
  const [importantNews, reports, recentNews] = await Promise.all([
    getFlashNews({ minImportance: 4, limit: 200 }),
    getDailyReports(100),
    getFlashNews({ limit: 300 }),
  ]);

  const newsPages: MetadataRoute.Sitemap = importantNews
    .filter((item) => Boolean(item.slug))
    .map((item) => ({
      url: absoluteUrl(`/news/${item.slug}`),
      lastModified: new Date(item.published_at),
      changeFrequency: "daily",
      priority: 0.8,
    }));

  const reportPages: MetadataRoute.Sitemap = reports.map((report) => ({
    url: absoluteUrl(`/reports/${report.slug}`),
    lastModified: new Date(report.published_at),
    changeFrequency: "weekly",
    priority: 0.8,
  }));

  // 個股聚合頁：核心權值股清單 + 近期快訊 tags 中出現的 4 碼台股代號
  const stockCodes = new Set<string>([
    ...POPULAR_STOCK_CODES,
    ...Object.keys(TAIWAN_STOCK_MAP),
  ]);
  for (const item of recentNews) {
    for (const tag of item.tags) {
      if (isTaiwanStockCode(tag)) stockCodes.add(tag.trim());
    }
  }

  const stockPages: MetadataRoute.Sitemap = Array.from(stockCodes)
    .sort()
    .map((code) => ({
      url: absoluteUrl(`/stock/${code}`),
      lastModified: now,
      changeFrequency: "hourly",
      priority: 0.6,
    }));

  return [...staticPages, ...newsPages, ...reportPages, ...stockPages];
}
