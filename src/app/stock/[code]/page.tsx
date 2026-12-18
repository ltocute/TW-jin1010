import { Fragment } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import {
  ArrowLeft,
  ArrowUpRight,
  Building2,
  Hash,
  Sparkles,
  Star,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import { AdSlot } from "@/components/AdSlot";
import { JsonLd } from "@/components/JsonLd";
import { absoluteUrl } from "@/lib/site";
import { COMPLIANCE_DISCLAIMER } from "@/data/mock-data";
import { formatTaiwanDateTime } from "@/lib/formatters";
import { getFlashNews } from "@/lib/queries";
import {
  getStockDisplayName,
  POPULAR_STOCK_CODES,
  TAIWAN_STOCK_MAP,
} from "@/lib/stocks";
import type { FlashNewsSentiment } from "@/types/database";

export const revalidate = 60;

interface StockPageProps {
  params: Promise<{ code: string }>;
}

export async function generateMetadata({
  params,
}: StockPageProps): Promise<Metadata> {
  const { code } = await params;
  const cleanCode = decodeURIComponent(code).trim().toUpperCase();
  const displayName = getStockDisplayName(cleanCode);
  const entity = TAIWAN_STOCK_MAP[cleanCode];

  const title = `${displayName} 即時新聞、重訊與美股連動快訊｜${cleanCode} 台股`;
  const description = (
    entity
      ? `即時追蹤 ${displayName}（${entity.sector}）相關台美連動快訊、上市櫃重訊與供應鏈影響解讀。${entity.usLinkage}。`
      : `即時追蹤 ${displayName} 相關台股重訊、美股供應鏈連動快訊與總經影響整理。`
  ).slice(0, 160);
  const path = `/stock/${cleanCode}`;

  return {
    title,
    description,
    keywords: [cleanCode, `${cleanCode}.TW`, entity?.name ?? cleanCode, "台股", "重訊", "美股連動"],
    alternates: { canonical: path },
    openGraph: {
      type: "website",
      locale: "zh_TW",
      url: path,
      title,
      description,
    },
    twitter: { card: "summary_large_image", title, description },
  };
}

function renderSentimentBadge(sentiment: FlashNewsSentiment | null) {
  if (sentiment === "bullish") {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-red-50 px-2 py-0.5 text-[11px] font-bold text-[#DC2626] ring-1 ring-red-200">
        <TrendingUp className="h-3 w-3" />
        偏多解讀
      </span>
    );
  }
  if (sentiment === "bearish") {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-green-50 px-2 py-0.5 text-[11px] font-bold text-[#16A34A] ring-1 ring-green-200">
        <TrendingDown className="h-3 w-3" />
        偏空留意
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-700 ring-1 ring-slate-200">
      <Sparkles className="h-3 w-3" />
      中性觀察
    </span>
  );
}

export default async function StockAggregatePage({ params }: StockPageProps) {
  const { code } = await params;
  const cleanCode = decodeURIComponent(code).trim().toUpperCase();
  const displayName = getStockDisplayName(cleanCode);
  const entity = TAIWAN_STOCK_MAP[cleanCode];

  const newsList = await getFlashNews({ tag: cleanCode, limit: 50 });

  const bullishCount = newsList.filter((n) => n.sentiment === "bullish").length;
  const bearishCount = newsList.filter((n) => n.sentiment === "bearish").length;
  const neutralCount = newsList.length - bullishCount - bearishCount;

  const collectionJsonLd = {
    "@context": "https://schema.org",
    "@type": "CollectionPage",
    name: `${displayName} 連動快訊聚合`,
    description:
      entity?.usLinkage ?? `統整 ${displayName} 相關之台美即時連動快訊`,
    inLanguage: "zh-TW",
    url: absoluteUrl(`/stock/${cleanCode}`),
    mainEntity: {
      "@type": "ItemList",
      numberOfItems: newsList.length,
      itemListElement: newsList.slice(0, 10).map((item, idx) => ({
        "@type": "ListItem",
        position: idx + 1,
        name: item.title,
        ...(item.slug ? { url: absoluteUrl(`/news/${item.slug}`) } : {}),
      })),
    },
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
        name: `${displayName} 連動新聞`,
        item: absoluteUrl(`/stock/${cleanCode}`),
      },
    ],
  };

  return (
    <>
      <JsonLd data={[collectionJsonLd, breadcrumbJsonLd]} />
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

        {/* 個股資訊標頭卡 */}
        <header className="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs sm:p-6">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1 rounded-md bg-[#0F172A] px-2.5 py-1 font-mono text-xs font-bold text-white">
                  <Building2 className="h-3.5 w-3.5" />
                  {cleanCode}.TW
                </span>
                {entity ? (
                  <span className="rounded-md bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-700">
                    {entity.sector}
                  </span>
                ) : null}
              </div>
              <h1 className="mt-2.5 text-xl font-extrabold text-[#0F172A] sm:text-2xl">
                {displayName} 台美連動即時快訊
              </h1>
              {entity ? (
                <p className="mt-1.5 text-xs leading-relaxed text-slate-600 sm:text-sm">
                  {entity.usLinkage}
                </p>
              ) : null}
            </div>

            {/* 情緒分布摘要 */}
            <div className="grid shrink-0 grid-cols-3 gap-2 rounded-lg bg-[#F8FAFC] p-3 text-center ring-1 ring-slate-200/80">
              <div className="px-2">
                <span className="block text-[10px] font-semibold text-slate-500">
                  偏多解讀
                </span>
                <span className="font-mono text-base font-extrabold text-[#DC2626] tabular-nums">
                  {bullishCount}
                </span>
              </div>
              <div className="border-x border-slate-200 px-2">
                <span className="block text-[10px] font-semibold text-slate-500">
                  中性觀察
                </span>
                <span className="font-mono text-base font-extrabold text-slate-700 tabular-nums">
                  {neutralCount}
                </span>
              </div>
              <div className="px-2">
                <span className="block text-[10px] font-semibold text-slate-500">
                  偏空留意
                </span>
                <span className="font-mono text-base font-extrabold text-[#16A34A] tabular-nums">
                  {bearishCount}
                </span>
              </div>
            </div>
          </div>
        </header>

        <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-12">
          {/* 左側快訊列表 */}
          <div className="lg:col-span-8">
            {newsList.length === 0 ? (
              <div className="rounded-xl border border-slate-200 bg-white p-10 text-center">
                <p className="text-sm font-bold text-[#0F172A]">
                  目前尚無標記「#{cleanCode}」的即時快訊
                </p>
                <p className="mt-1.5 text-xs text-slate-500">
                  您可以瀏覽其他熱門權值股連動專頁，或返回首頁查看最新台美市場快訊。
                </p>
                <Link
                  href="/"
                  className="mt-4 inline-flex items-center rounded-lg bg-[#0F172A] px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
                >
                  瀏覽全部即時快訊
                </Link>
              </div>
            ) : (
              <div className="space-y-4">
                {newsList.map((news, idx) => {
                  const isHighImportance = news.importance >= 4;
                  return (
                    <Fragment key={news.id}>
                      <article
                        className={`rounded-xl border bg-white p-4 shadow-2xs sm:p-5 ${
                          isHighImportance
                            ? "border-red-200 border-l-4 border-l-[#DC2626] bg-red-50/25"
                            : "border-slate-200"
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <time
                              dateTime={news.published_at}
                              className="font-mono text-xs font-semibold text-slate-500 tabular-nums"
                            >
                              {formatTaiwanDateTime(news.published_at)}
                            </time>
                            <div className="inline-flex items-center gap-0.5">
                              {Array.from({ length: 5 }).map((_, starIdx) => (
                                <Star
                                  key={starIdx}
                                  className={`h-3 w-3 ${
                                    starIdx < news.importance
                                      ? isHighImportance
                                        ? "fill-[#DC2626] text-[#DC2626]"
                                        : "fill-amber-400 text-amber-400"
                                      : "text-slate-200"
                                  }`}
                                />
                              ))}
                            </div>
                          </div>
                          {news.slug ? (
                            <Link
                              href={`/news/${news.slug}`}
                              className="inline-flex items-center gap-0.5 text-xs font-semibold text-slate-600 hover:text-[#0F172A] hover:underline"
                            >
                              完整快訊頁
                              <ArrowUpRight className="h-3.5 w-3.5" />
                            </Link>
                          ) : null}
                        </div>

                        <h2
                          className={`mt-2 text-base leading-snug ${
                            isHighImportance
                              ? "font-extrabold text-[#DC2626]"
                              : "font-bold text-[#0F172A]"
                          }`}
                        >
                          {news.slug ? (
                            <Link
                              href={`/news/${news.slug}`}
                              className="hover:underline"
                            >
                              {news.title}
                            </Link>
                          ) : (
                            news.title
                          )}
                        </h2>

                        <p className="mt-1.5 text-xs leading-relaxed text-slate-700 sm:text-sm">
                          {news.content}
                        </p>

                        {news.tw_impact ? (
                          <div className="mt-3 rounded-lg border border-slate-200/90 bg-[#F8FAFC] p-3">
                            <div className="flex items-center justify-between">
                              {renderSentimentBadge(news.sentiment)}
                              <span className="text-[10px] text-slate-400">
                                AI 台股連動解讀
                              </span>
                            </div>
                            <p className="mt-1.5 text-xs font-medium leading-relaxed text-[#0F172A]">
                              {news.tw_impact}
                            </p>
                            <p className="mt-2 border-t border-slate-200/80 pt-1.5 text-[10px] text-slate-400">
                              {COMPLIANCE_DISCLAIMER}
                            </p>
                          </div>
                        ) : null}
                      </article>

                      {(idx + 1) % 8 === 0 ? (
                        <AdSlot
                          slotId={`stock-${cleanCode}-infeed-${Math.floor((idx + 1) / 8)}`}
                          format="in-feed"
                        />
                      ) : null}
                    </Fragment>
                  );
                })}
              </div>
            )}
          </div>

          {/* 右側熱門個股導覽與 Sticky 廣告 */}
          <aside className="space-y-5 lg:col-span-4">
            <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
              <div className="flex items-center gap-1.5">
                <Hash className="h-4 w-4 text-[#0F172A]" />
                <h2 className="text-sm font-bold text-[#0F172A]">
                  熱門台美連動個股專頁
                </h2>
              </div>
              <div className="mt-3 flex flex-wrap gap-1.5">
                {POPULAR_STOCK_CODES.map((stockCode) => {
                  const stockInfo = TAIWAN_STOCK_MAP[stockCode];
                  const isCurrent = stockCode === cleanCode;
                  return (
                    <Link
                      key={stockCode}
                      href={`/stock/${stockCode}`}
                      className={`rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${
                        isCurrent
                          ? "bg-[#0F172A] text-white"
                          : "bg-[#F8FAFC] text-slate-700 ring-1 ring-slate-200 hover:bg-slate-100"
                      }`}
                    >
                      {stockInfo ? `${stockInfo.name} ${stockCode}` : stockCode}
                    </Link>
                  );
                })}
              </div>
            </section>

            <div className="lg:sticky lg:top-20">
              <AdSlot slotId="stock-page-sidebar" format="sidebar" />
            </div>
          </aside>
        </div>
      </div>
    </>
  );
}
