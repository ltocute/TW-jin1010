import {
  getDailyReports,
  getEconomicEvents,
  getFlashNews,
  getMarketTickers,
} from "@/lib/queries";
import { formatTaiwanDateTime } from "@/lib/formatters";
import { absoluteUrl, SITE_DESCRIPTION, SITE_NAME } from "@/lib/site";

export const revalidate = 300;

export async function GET() {
  const [tickers, news, events, reports] = await Promise.all([
    getMarketTickers(),
    getFlashNews({ limit: 20 }),
    getEconomicEvents({ dateRange: "all" }),
    getDailyReports(4),
  ]);

  const nowIso = new Date().toISOString();
  const lines: string[] = [
    `# ${SITE_NAME} — 即時機器可讀財經摘要 (llms-full.txt)`,
    "",
    `> ${SITE_DESCRIPTION}`,
    `> 生成時間 (UTC): ${nowIso} | 網站首頁: ${absoluteUrl("/")}`,
    "",
    "## 1. 台美即時連動指標 (Market Tickers)",
    "",
    "| 代號 | 名稱 | 最新報價 | 漲跌幅 (%) | 更新時間 (UTC+8) |",
    "| :--- | :--- | ---: | ---: | :--- |",
    ...tickers.map(
      (t) =>
        `| ${t.symbol} | ${t.name} | ${t.price ?? "—"} | ${
          t.change_pct !== null ? `${t.change_pct >= 0 ? "+" : ""}${t.change_pct.toFixed(2)}%` : "—"
        } | ${formatTaiwanDateTime(t.updated_at)} |`
    ),
    "",
    "## 2. 最新台美政經與台股產業鏈即時新聞（最新 20 則）",
    "",
  ];

  for (const item of news) {
    const url = item.slug ? absoluteUrl(`/news/${item.slug}`) : absoluteUrl("/");
    lines.push(
      `### [${item.importance}★] ${item.title}`,
      `- 時間 (UTC+8)：${formatTaiwanDateTime(item.published_at)} | 來源：${item.source_name ?? "市場整理"} | 網址：${url}`,
      `- 摘要：${item.content}`,
      ...(item.tw_impact ? [`- 台股連動解讀：${item.tw_impact}`] : []),
      ...(item.tags.length > 0 ? [`- 相關標籤：${item.tags.join("、")}`] : []),
      ""
    );
  }

  lines.push(
    "## 3. 台美日重要財經日曆與美股關鍵科技股財報（3★ 重點）",
    "",
    "| 台灣時間 (UTC+8) | 地區 | 事件名稱 | 前值 | 預期值 | 公佈值 | 台股影響 |",
    "| :--- | :---: | :--- | :---: | :---: | :---: | :---: |",
    ...events
      .filter((e) => e.importance === 3)
      .slice(0, 25)
      .map(
        (e) =>
          `| ${formatTaiwanDateTime(e.event_time)} | ${e.country} | ${e.title} | ${
            e.previous_val ?? "—"
          } | ${e.forecast_val ?? "—"} | ${e.actual_val ?? "待公佈"} | ${
            e.impact_label ?? "pending"
          } |`
      ),
    "",
    "## 4. 最新每 6 小時台美綜合報告",
    ""
  );

  for (const rep of reports) {
    lines.push(
      `### ${rep.title}`,
      `- 發佈時間 (UTC+8)：${formatTaiwanDateTime(rep.published_at)} | 完整報告：${absoluteUrl(`/reports/${rep.slug}`)}`,
      ...rep.summary_bullets.map((b) => `- ${b}`),
      ""
    );
  }

  lines.push(
    "## 免責聲明",
    "本站資訊與 AI 連動分析僅供客觀數據整理與市場參考，不構成任何投資建議或買賣依據，投資人應獨立判斷並自負風險。"
  );

  return new Response(lines.join("\n"), {
    headers: {
      "Content-Type": "text/markdown; charset=utf-8",
      "Cache-Control": "public, s-maxage=300, stale-while-revalidate=600",
    },
  });
}
