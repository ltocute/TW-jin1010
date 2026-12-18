import { getDailyReports, getFlashNews } from "@/lib/queries";
import { absoluteUrl, SITE_DESCRIPTION, SITE_NAME } from "@/lib/site";

export const revalidate = 300;

function escapeXml(str: string): string {
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

export async function GET() {
  const [news, reports] = await Promise.all([
    getFlashNews({ limit: 30 }),
    getDailyReports(6),
  ]);

  const entries: {
    title: string;
    link: string;
    guid: string;
    pubDate: string;
    description: string;
    category: string;
  }[] = [
    ...news.map((item) => ({
      title: `${item.importance >= 4 ? "【重點】" : ""}${item.title}`,
      link: item.slug ? absoluteUrl(`/news/${item.slug}`) : absoluteUrl("/"),
      guid: item.slug ? absoluteUrl(`/news/${item.slug}`) : `${absoluteUrl("/")}#news-${item.id}`,
      pubDate: new Date(item.published_at).toUTCString(),
      description: item.tw_impact
        ? `${item.content} 【台股連動解讀】${item.tw_impact}`
        : item.content,
      category: item.category ?? "tw_stock",
    })),
    ...reports.map((rep) => ({
      title: `【綜合報告】${rep.title}`,
      link: absoluteUrl(`/reports/${rep.slug}`),
      guid: absoluteUrl(`/reports/${rep.slug}`),
      pubDate: new Date(rep.published_at).toUTCString(),
      description: rep.summary_bullets.join("；"),
      category: "report",
    })),
  ].sort(
    (a, b) => new Date(b.pubDate).getTime() - new Date(a.pubDate).getTime()
  );

  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>${escapeXml(SITE_NAME)}</title>
    <link>${escapeXml(absoluteUrl("/"))}</link>
    <atom:link href="${escapeXml(absoluteUrl("/feed.xml"))}" rel="self" type="application/rss+xml" />
    <description>${escapeXml(SITE_DESCRIPTION)}</description>
    <language>zh-Hant-TW</language>
    <lastBuildDate>${new Date().toUTCString()}</lastBuildDate>
${entries
  .map(
    (e) => `    <item>
      <title>${escapeXml(e.title)}</title>
      <link>${escapeXml(e.link)}</link>
      <guid isPermaLink="${e.guid.startsWith("http") ? "true" : "false"}">${escapeXml(e.guid)}</guid>
      <pubDate>${e.pubDate}</pubDate>
      <category>${escapeXml(e.category)}</category>
      <description>${escapeXml(e.description)}</description>
    </item>`
  )
  .join("\n")}
  </channel>
</rss>`;

  return new Response(xml, {
    headers: {
      "Content-Type": "application/rss+xml; charset=utf-8",
      "Cache-Control": "public, s-maxage=300, stale-while-revalidate=600",
    },
  });
}
