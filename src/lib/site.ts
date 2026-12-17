/**
 * 全站網址與品牌設定
 * 一律透過 NEXT_PUBLIC_SITE_URL 組合 Canonical、Sitemap 與 JSON-LD 網址，嚴禁寫死網域。
 */

const RAW_SITE_URL = process.env.NEXT_PUBLIC_SITE_URL?.trim() || "https://example.com";

export const SITE_URL = RAW_SITE_URL.replace(/\/+$/, "");

export const SITE_NAME = "台股戰情 TW-Jin10";

export const SITE_DESCRIPTION =
  "專注台股與美股高度連動的 7×24 極速財經快訊與台美財經日曆。涵蓋台積電 ADR、費城半導體、輝達 NVDA、上市櫃重訊與前值／預期／公佈值對比及台股連動白話解讀。";

/** 將站內相對路徑轉為絕對網址 */
export function absoluteUrl(path = "/"): string {
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return normalized === "/" ? `${SITE_URL}/` : `${SITE_URL}${normalized}`;
}

export const PUBLISHER_JSON_LD = {
  "@type": "Organization",
  name: SITE_NAME,
  url: absoluteUrl("/"),
} as const;
