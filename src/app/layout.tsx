import type { Metadata } from "next";
import Script from "next/script";
import { AdSlot } from "@/components/AdSlot";
import { Footer } from "@/components/Footer";
import { Navbar } from "@/components/Navbar";
import { TopTickerBar } from "@/components/TopTickerBar";
import { getMarketTickers } from "@/lib/queries";
import { SITE_DESCRIPTION, SITE_NAME, SITE_URL } from "@/lib/site";
import { isSupabaseConfigured } from "@/lib/supabase";
import "./globals.css";

export const revalidate = 60;

const ADSENSE_CLIENT_ID = process.env.NEXT_PUBLIC_ADSENSE_CLIENT_ID?.trim() ?? "";
const HAS_ADSENSE = /^ca-pub-\d{10,20}$/.test(ADSENSE_CLIENT_ID);

const DEFAULT_TITLE = `${SITE_NAME}｜台美政治財金即時新聞匯集・台股產業鏈連動終端`;

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: {
    default: DEFAULT_TITLE,
    template: `%s｜${SITE_NAME}`,
  },
  description: SITE_DESCRIPTION,
  keywords: [
    "台股即時新聞",
    "台美連動",
    "台股戰情",
    "台積電 ADR",
    "費城半導體",
    "輝達 NVDA",
    "台美日財經日曆",
    "美股財報日曆",
    "台股重訊",
    "總經數據",
  ],
  applicationName: SITE_NAME,
  alternates: {
    canonical: "/",
    types: {
      "application/rss+xml": "/feed.xml",
    },
  },
  openGraph: {
    type: "website",
    locale: "zh_TW",
    siteName: SITE_NAME,
    url: "/",
    title: DEFAULT_TITLE,
    description: SITE_DESCRIPTION,
    images: [
      {
        url: "/opengraph-image",
        width: 1200,
        height: 630,
        alt: DEFAULT_TITLE,
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: DEFAULT_TITLE,
    description: SITE_DESCRIPTION,
    images: ["/opengraph-image"],
  },
  robots: {
    index: true,
    follow: true,
    googleBot: {
      index: true,
      follow: true,
      "max-snippet": -1,
      "max-image-preview": "large",
      "max-video-preview": -1,
    },
  },
};

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const tickers = await getMarketTickers();

  return (
    <html lang="zh-Hant-TW">
      <body className="flex min-h-screen flex-col bg-white text-[#0F172A]">
        <Navbar isConfigured={isSupabaseConfigured} />
        <TopTickerBar tickers={tickers} />
        <main className="flex-1">{children}</main>
        <Footer />
        {/* 手機版底部可關閉錨定廣告預留位 (Zero CLS) */}
        <AdSlot slotId="mobile-bottom-anchor" format="anchor" />
        {HAS_ADSENSE ? (
          <Script
            id="google-adsense"
            async
            strategy="afterInteractive"
            crossOrigin="anonymous"
            src={`https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=${ADSENSE_CLIENT_ID}`}
          />
        ) : null}
      </body>
    </html>
  );
}
