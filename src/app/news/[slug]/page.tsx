import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import {
  ArrowLeft,
  ArrowUpRight,
  Clock,
  ExternalLink,
  Hash,
  Sparkles,
  Star,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import { AdSlot } from "@/components/AdSlot";
import { JsonLd } from "@/components/JsonLd";
import { COMPLIANCE_DISCLAIMER } from "@/data/mock-data";
import { formatTaiwanDateTime, formatTaiwanTime } from "@/lib/formatters";
import { getFlashNews, getFlashNewsBySlug } from "@/lib/queries";
import { absoluteUrl, PUBLISHER_JSON_LD } from "@/lib/site";
import { getStockDisplayName, isTaiwanStockCode } from "@/lib/stocks";
import type { FlashNewsCategory, FlashNewsSentiment } from "@/types/database";

export const revalidate = 60;

interface NewsDetailPageProps {
  params: Promise<{ slug: string }>;
}

const CATEGORY_LABEL: Record<FlashNewsCategory, string> = {
  us_market: "美股連動",
  tw_stock: "台股盤況",
  macro: "總經／政策",
  mops: "台股重訊",
  industry: "產業動態",
};

export async function generateMetadata({
  params,
}: NewsDetailPageProps): Promise<Metadata> {
  const { slug } = await params;
  const news = await getFlashNewsBySlug(slug);

  if (!news) {
    return {
      title: "找不到此快訊",
      description: "此財經快訊不存在或已下架，請返回台股戰情首頁瀏覽最新資訊。",
      robots: { index: false, follow: true },
    };
  }

  const stockNames = news.tags.filter(isTaiwanStockCode).map(getStockDisplayName);
  const title = `${news.title}｜台股連動快訊`;
  const baseDesc = news.tw_impact
    ? `${news.content} 台股連動解讀：${news.tw_impact}`
    : news.content;
  const description = (
    stockNames.length > 0 ? `【${stockNames.slice(0, 3).join("、")}】${baseDesc}` : baseDesc
  ).slice(0, 160);
  const path = `/news/${news.slug ?? slug}`;

  return {
    title,
    description,
    keywords: [...news.tags, "台股", "台美連動", "即時快訊"],
    alternates: { canonical: path },
    openGraph: {
      type: "article",
      locale: "zh_TW",
      url: path,
      title,
      description,
      publishedTime: news.published_at,
      modifiedTime: news.published_at,
      tags: news.tags,
    },
    twitter: { card: "summary_large_image", title, description },
  };
}

function renderSentimentBadge(sentiment: FlashNewsSentiment | null) {
  if (sentiment === "bullish") {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-red-50 px-2.5 py-1 text-xs font-bold text-[#DC2626] ring-1 ring-red-200">
        <TrendingUp className="h-3.5 w-3.5" />
        台股連動：偏多解讀
      </span>
    );
  }
  if (sentiment === "bearish") {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-green-50 px-2.5 py-1 text-xs font-bold text-[#16A34A] ring-1 ring-green-200">
        <TrendingDown className="h-3.5 w-3.5" />
        台股連動：偏空留意
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-700 ring-1 ring-slate-200">
      <Sparkles className="h-3.5 w-3.5" />
      台股連動：中性觀察
    </span>
  );
}

export default async function NewsDetailPage({ params }: NewsDetailPageProps) {
  const { slug } = await params;
  const news = await getFlashNewsBySlug(slug);

  if (!news) {
    notFound();
  }

  // 抓取近期同標籤快訊（優先取第一個核心標籤）
  const primaryTag = news.tags[0];
  const relatedRaw = primaryTag
    ? await getFlashNews({ tag: primaryTag, limit: 7 })
    : await getFlashNews({ limit: 7 });
  const relatedNews = relatedRaw
    .filter((item) => item.id !== news.id)
    .slice(0, 6);

  const isHighImportance = news.importance >= 4;

  const stockCodes = news.tags.filter(isTaiwanStockCode);
  const pageUrl = absoluteUrl(`/news/${news.slug ?? slug}`);

  const newsArticleJsonLd = {
    "@context": "https://schema.org",
    "@type": "NewsArticle",
    headline: news.title,
    articleBody: news.content,
    datePublished: news.published_at,
    dateModified: news.published_at,
    inLanguage: "zh-TW",
    url: pageUrl,
    mainEntityOfPage: pageUrl,
    image: [absoluteUrl("/opengraph-image")],
    keywords: news.tags.join(", "),
    publisher: PUBLISHER_JSON_LD,
    author: PUBLISHER_JSON_LD,
    speakable: {
      "@type": "SpeakableSpecification",
      cssSelector: ["h1", "article p"],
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
        name: news.title,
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
            返回 7×24 即時快訊時間軸
          </Link>
        </nav>

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          {/* 主內容區 */}
          <article className="lg:col-span-8">
            <div
              className={`rounded-xl border bg-white p-5 shadow-2xs sm:p-7 ${
                isHighImportance
                  ? "border-red-200 border-l-4 border-l-[#DC2626]"
                  : "border-slate-200"
              }`}
            >
              {/* Meta 標籤列 */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  {isHighImportance ? (
                    <span className="rounded bg-[#DC2626] px-2 py-0.5 text-xs font-bold text-white">
                      重點標紅 {news.importance}★
                    </span>
                  ) : null}
                  <div
                    className="inline-flex items-center gap-0.5"
                    aria-label={`重要度 ${news.importance} 顆星`}
                  >
                    {Array.from({ length: 5 }).map((_, idx) => (
                      <Star
                        key={idx}
                        className={`h-3.5 w-3.5 ${
                          idx < news.importance
                            ? isHighImportance
                              ? "fill-[#DC2626] text-[#DC2626]"
                              : "fill-amber-400 text-amber-400"
                            : "text-slate-200"
                        }`}
                      />
                    ))}
                  </div>
                  {news.category ? (
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-semibold text-slate-700">
                      {CATEGORY_LABEL[news.category]}
                    </span>
                  ) : null}
                </div>

                <time
                  dateTime={news.published_at}
                  className="inline-flex items-center gap-1 font-mono text-xs text-slate-500 tabular-nums"
                >
                  <Clock className="h-3.5 w-3.5" />
                  {formatTaiwanDateTime(news.published_at)} (UTC+8)
                </time>
              </div>

              {/* 標題與內文 */}
              <h1
                className={`mt-4 text-xl leading-snug sm:text-2xl ${
                  isHighImportance
                    ? "font-extrabold text-[#DC2626]"
                    : "font-extrabold text-[#0F172A]"
                }`}
              >
                {news.title}
              </h1>

              <p className="mt-4 text-sm leading-8 text-[#0F172A] sm:text-base">
                {news.content}
              </p>

              {/* 台股連動解讀 + 法定免責聲明 */}
              {news.tw_impact ? (
                <section
                  aria-label="台股連動白話解讀"
                  className="mt-6 rounded-xl border border-slate-200 bg-[#F8FAFC] p-4 sm:p-5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    {renderSentimentBadge(news.sentiment)}
                    <span className="text-xs font-medium text-slate-400">
                      AI 台美供應鏈連動解讀
                    </span>
                  </div>
                  <p className="mt-3 text-sm font-semibold leading-relaxed text-[#0F172A] sm:text-base">
                    {news.tw_impact}
                  </p>
                  <p className="mt-3 border-t border-slate-200 pt-2.5 text-[11px] leading-relaxed text-slate-500">
                    {COMPLIANCE_DISCLAIMER}
                  </p>
                </section>
              ) : null}

              {/* 相關標籤與個股專頁導覽 */}
              {news.tags.length > 0 ? (
                <div className="mt-6 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4">
                  <span className="inline-flex items-center gap-1 text-xs font-bold text-slate-500">
                    <Hash className="h-3.5 w-3.5" />
                    相關連動標籤：
                  </span>
                  {news.tags.map((tag) =>
                    isTaiwanStockCode(tag) ? (
                      <Link
                        key={tag}
                        href={`/stock/${tag}`}
                        className="inline-flex items-center gap-1 rounded-full bg-[#0F172A] px-3 py-1 text-xs font-semibold text-white transition hover:bg-slate-800"
                      >
                        {getStockDisplayName(tag)} 個股專頁
                        <ArrowUpRight className="h-3 w-3" />
                      </Link>
                    ) : (
                      <span
                        key={tag}
                        className="inline-flex items-center rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-700"
                      >
                        #{tag}
                      </span>
                    )
                  )}
                </div>
              ) : null}

              {/* 原始來源 */}
              {news.source_name ? (
                <div className="mt-4 flex items-center justify-between text-xs text-slate-500">
                  <span>資訊來源：{news.source_name}</span>
                  {news.source_url ? (
                    <a
                      href={news.source_url}
                      target="_blank"
                      rel="noopener noreferrer nofollow"
                      className="inline-flex items-center gap-1 font-semibold text-slate-700 hover:text-[#0F172A] hover:underline"
                    >
                      查看原始出處
                      <ExternalLink className="h-3.5 w-3.5" />
                    </a>
                  ) : null}
                </div>
              ) : null}
            </div>

            {/* 原生廣告位 */}
            <div className="mt-5">
              <AdSlot slotId="news-detail-infeed" format="in-feed" />
            </div>

            {/* 近期同標籤快訊 */}
            <section
              aria-label="近期同標籤快訊"
              className="mt-6 rounded-xl border border-slate-200 bg-white p-5 shadow-2xs"
            >
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <h2 className="text-base font-extrabold text-[#0F172A]">
                  {primaryTag
                    ? `近期「#${primaryTag}」相關快訊`
                    : "近期市場焦點快訊"}
                </h2>
                {primaryTag && isTaiwanStockCode(primaryTag) ? (
                  <Link
                    href={`/stock/${primaryTag}`}
                    className="text-xs font-semibold text-[#DC2626] hover:underline"
                  >
                    查看全部 {primaryTag} 連動快訊 →
                  </Link>
                ) : null}
              </div>

              {relatedNews.length === 0 ? (
                <p className="py-6 text-center text-xs text-slate-500">
                  暫無其他同標籤快訊
                </p>
              ) : (
                <ul className="divide-y divide-slate-100">
                  {relatedNews.map((item) => {
                    const isImportant = item.importance >= 4;
                    return (
                      <li key={item.id} className="py-3.5 first:pt-3 last:pb-1">
                        <div className="flex items-start gap-3">
                          <span className="mt-0.5 shrink-0 font-mono text-xs font-semibold text-slate-400 tabular-nums">
                            {formatTaiwanTime(item.published_at)}
                          </span>
                          <div className="min-w-0 flex-1">
                            {item.slug ? (
                              <Link
                                href={`/news/${item.slug}`}
                                className={`text-sm leading-snug hover:underline ${
                                  isImportant
                                    ? "font-bold text-[#DC2626]"
                                    : "font-semibold text-[#0F172A]"
                                }`}
                              >
                                {item.title}
                              </Link>
                            ) : (
                              <p
                                className={`text-sm leading-snug ${
                                  isImportant
                                    ? "font-bold text-[#DC2626]"
                                    : "font-semibold text-[#0F172A]"
                                }`}
                              >
                                {item.title}
                              </p>
                            )}
                            {item.tw_impact ? (
                              <p className="mt-1 line-clamp-2 text-xs text-slate-600">
                                {item.tw_impact}
                              </p>
                            ) : null}
                          </div>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>
          </article>

          {/* 右側側邊欄 */}
          <aside className="space-y-5 lg:col-span-4">
            <div className="lg:sticky lg:top-20">
              <AdSlot slotId="news-detail-sidebar" format="sidebar" />
            </div>
          </aside>
        </div>
      </div>
    </>
  );
}
