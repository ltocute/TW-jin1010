import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import {
  ArrowLeft,
  CheckCircle2,
  Clock,
  FileText,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { AdSlot } from "@/components/AdSlot";
import { JsonLd } from "@/components/JsonLd";
import { MarkdownRenderer } from "@/components/MarkdownRenderer";
import { COMPLIANCE_DISCLAIMER } from "@/data/mock-data";
import { formatTaiwanDateLabel, formatTaiwanDateTime } from "@/lib/formatters";
import { getDailyReportBySlug, getDailyReports } from "@/lib/queries";
import { absoluteUrl, PUBLISHER_JSON_LD } from "@/lib/site";
import { getStockDisplayName } from "@/lib/stocks";

/** 從報告本文擷取「公司名稱 (代號.TW)」格式的台股實體 */
function extractStockCodes(markdown: string): string[] {
  const codes = new Set<string>();
  for (const match of markdown.matchAll(/\((\d{4})\.TW\)/g)) {
    codes.add(match[1]);
  }
  return Array.from(codes).slice(0, 12);
}

export const revalidate = 60;

interface ReportDetailPageProps {
  params: Promise<{ slug: string }>;
}

export async function generateMetadata({
  params,
}: ReportDetailPageProps): Promise<Metadata> {
  const { slug } = await params;
  const report = await getDailyReportBySlug(slug);

  if (!report) {
    return {
      title: "找不到此盤前／盤後報告",
      description: "此財經報告不存在或已下架，請返回台股戰情首頁瀏覽最新快訊。",
      robots: { index: false, follow: true },
    };
  }

  const isComprehensive = report.slug.includes("comprehensive");
  const typeLabel = isComprehensive
    ? "6 小時綜合報告"
    : report.report_type === "pre_market"
      ? "盤前早報"
      : "盤後覆盤";
  const summaryDesc =
    report.summary_bullets.length > 0
      ? report.summary_bullets.slice(0, 2).join("；")
      : `${typeLabel}深度台美股市連動整理`;

  const title = `${report.title}｜台股${typeLabel}`;
  const description = summaryDesc.slice(0, 160);
  const path = `/reports/${report.slug}`;

  return {
    title,
    description,
    keywords: ["台股", typeLabel, "台美連動", "費城半導體", "台積電ADR"],
    alternates: { canonical: path },
    openGraph: {
      type: "article",
      locale: "zh_TW",
      url: path,
      title,
      description,
      publishedTime: report.published_at,
      modifiedTime: report.published_at,
    },
    twitter: { card: "summary_large_image", title, description },
  };
}

export default async function ReportDetailPage({
  params,
}: ReportDetailPageProps) {
  const { slug } = await params;
  const [report, recentReports] = await Promise.all([
    getDailyReportBySlug(slug),
    getDailyReports(6),
  ]);

  if (!report) {
    notFound();
  }

  const otherReports = recentReports
    .filter((r) => r.id !== report.id)
    .slice(0, 5);
  const isComprehensive = report.slug.includes("comprehensive");
  const isPreMarket = report.report_type === "pre_market";
  const typeLabel = isComprehensive
    ? "6H 綜合報告"
    : isPreMarket
      ? "盤前早報"
      : "盤後覆盤";

  const pageUrl = absoluteUrl(`/reports/${report.slug}`);
  const stockCodes = extractStockCodes(report.content_md);

  const newsArticleJsonLd = {
    "@context": "https://schema.org",
    "@type": "NewsArticle",
    headline: report.title,
    datePublished: report.published_at,
    dateModified: report.published_at,
    inLanguage: "zh-TW",
    url: pageUrl,
    mainEntityOfPage: pageUrl,
    image: [absoluteUrl("/opengraph-image")],
    articleSection: typeLabel,
    description: report.summary_bullets.join(" "),
    publisher: PUBLISHER_JSON_LD,
    author: PUBLISHER_JSON_LD,
    speakable: {
      "@type": "SpeakableSpecification",
      cssSelector: ["h1", "section[aria-label='30秒重點摘要']"],
    },
    ...(stockCodes.length > 0
      ? {
          about: stockCodes.map((code) => ({
            "@type": "Corporation",
            name: getStockDisplayName(code),
            tickerSymbol: `${code}.TW`,
            url: absoluteUrl(`/stock/${code}`),
          })),
        }
      : {}),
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
        name: typeLabel,
        item: pageUrl,
      },
    ],
  };

  return (
    <>
      <JsonLd data={[newsArticleJsonLd, breadcrumbJsonLd]} />
      <div className="mx-auto max-w-7xl px-3 py-6 sm:px-6">
        <nav aria-label="麵包屑導覽" className="mb-4">
          <Link
            href="/"
            className="inline-flex items-center gap-1 text-xs font-semibold text-slate-500 transition hover:text-[#0F172A]"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            返回 7×24 即時快訊首頁
          </Link>
        </nav>

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          {/* 主報告長文區 */}
          <article className="lg:col-span-8">
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs sm:p-8">
              {/* 類型徽章與發佈時間 */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span
                  className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-bold ring-1 ${
                    isPreMarket
                      ? "bg-amber-50 text-amber-800 ring-amber-200"
                      : "bg-indigo-50 text-indigo-700 ring-indigo-200"
                  }`}
                >
                  <FileText className="h-3.5 w-3.5" />
                  {typeLabel}
                </span>
                <time
                  dateTime={report.published_at}
                  className="inline-flex items-center gap-1 font-mono text-xs text-slate-500 tabular-nums"
                >
                  <Clock className="h-3.5 w-3.5" />
                  {formatTaiwanDateTime(report.published_at)} (UTC+8)
                </time>
              </div>

              {/* 標題 */}
              <h1 className="mt-4 text-xl font-extrabold leading-snug text-[#0F172A] sm:text-2xl">
                {report.title}
              </h1>

              {/* AGENTS.md 5.2 GEO 強制規範：開頭 30 秒重點摘要區塊 */}
              <section
                aria-label="30秒重點摘要"
                className="mt-5 rounded-xl border border-slate-200 bg-[#F8FAFC] p-4 sm:p-5"
              >
                <div className="flex items-center gap-2">
                  <Sparkles className="h-4 w-4 text-[#DC2626]" />
                  <h2 className="text-sm font-extrabold text-[#0F172A]">
                    30 秒重點摘要
                  </h2>
                </div>
                {report.summary_bullets.length > 0 ? (
                  <ul className="mt-3 space-y-2">
                    {report.summary_bullets.map((bullet, idx) => (
                      <li
                        key={idx}
                        className="flex items-start gap-2 text-xs leading-relaxed font-medium text-[#0F172A] sm:text-sm"
                      >
                        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#DC2626]" />
                        <span>{bullet}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="mt-2 text-xs text-slate-500">
                    本篇報告暫無條列摘要。
                  </p>
                )}
              </section>

              {/* 深度報告本文與 Markdown 數據表格 */}
              <div className="mt-6">
                <MarkdownRenderer content={report.content_md} />
              </div>

              {/* 合規免責聲明 */}
              <div className="mt-8 rounded-lg border border-slate-200 bg-[#F8FAFC] p-4">
                <div className="flex items-start gap-2 text-xs leading-relaxed text-slate-600">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
                  <p>{COMPLIANCE_DISCLAIMER}</p>
                </div>
              </div>
            </div>

            <div className="mt-5">
              <AdSlot slotId="report-detail-infeed" format="in-feed" />
            </div>
          </article>

          {/* 右側近期報告列表與 Sticky 廣告 */}
          <aside className="space-y-5 lg:col-span-4">
            <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
              <h2 className="text-sm font-bold text-[#0F172A]">
                近期 6 小時綜合報告
              </h2>
              {otherReports.length === 0 ? (
                <p className="mt-3 text-xs text-slate-500">
                  暫無其他近期深度報告
                </p>
              ) : (
                <ul className="mt-3 divide-y divide-slate-100">
                  {otherReports.map((item) => (
                    <li key={item.id} className="py-2.5 first:pt-0 last:pb-0">
                      <Link
                        href={`/reports/${item.slug}`}
                        className="block rounded-lg p-1.5 transition hover:bg-[#F8FAFC]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                              item.slug.includes("comprehensive")
                                ? "bg-red-50 text-[#DC2626]"
                                : item.report_type === "pre_market"
                                  ? "bg-amber-50 text-amber-800"
                                  : "bg-indigo-50 text-indigo-700"
                            }`}
                          >
                            {item.slug.includes("comprehensive")
                              ? "6H 綜合報告"
                              : item.report_type === "pre_market"
                                ? "盤前早報"
                                : "盤後覆盤"}
                          </span>
                          <span className="font-mono text-[11px] text-slate-400">
                            {formatTaiwanDateLabel(item.published_at)}
                          </span>
                        </div>
                        <p className="mt-1 text-xs font-bold leading-snug text-[#0F172A]">
                          {item.title}
                        </p>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <div className="lg:sticky lg:top-20">
              <AdSlot slotId="report-detail-sidebar" format="sidebar" />
            </div>
          </aside>
        </div>
      </div>
    </>
  );
}
