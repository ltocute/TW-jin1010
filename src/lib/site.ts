/**
 * 全站網址與品牌設定
 * 一律透過 NEXT_PUBLIC_SITE_URL 組合 Canonical、Sitemap 與 JSON-LD 網址，嚴禁寫死網域。
 */

const RAW_SITE_URL = process.env.NEXT_PUBLIC_SITE_URL?.trim() || "https://example.com";

export const SITE_URL = RAW_SITE_URL.replace(/\/+$/, "");

export const SITE_NAME = "台股戰情 TW-Jin10";

export const SITE_DESCRIPTION =
  "專注台美政治財金即時新聞匯集與台股產業鏈連動分析。盤中每 10 分鐘即時篩選影響台股產業鏈的台美政治與財經情報，每 6 小時自動產生綜合報告，並提供台美日財經日曆。";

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
