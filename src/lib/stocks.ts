/**
 * 台灣上市櫃常見權值與台美供應鏈核心個股實體對照表
 * 遵循 AGENTS.md 5.2 GEO 實體標準化規範（例如：台積電 (2330.TW)）
 */

export interface StockEntityInfo {
  code: string;
  name: string;
  sector: string;
  usLinkage: string;
}

export const TAIWAN_STOCK_MAP: Record<string, StockEntityInfo> = {
  "2330": {
    code: "2330",
    name: "台積電",
    sector: "半導體晶圓代工",
    usLinkage: "高度連動台積電 ADR (TSM)、費城半導體 (^SOX) 與輝達 (NVDA)",
  },
  "2317": {
    code: "2317",
    name: "鴻海",
    sector: "AI 伺服器組裝與電子代工",
    usLinkage: "高度連動輝達 (NVDA) GB200 機櫃出貨與蘋果 (AAPL) 供應鏈",
  },
  "2382": {
    code: "2382",
    name: "廣達",
    sector: "雲端 AI 伺服器代工",
    usLinkage: "高度連動北美四大 CSP 資本支出與輝達 (NVDA) 伺服器拉貨",
  },
  "2454": {
    code: "2454",
    name: "聯發科",
    sector: "IC 設計 / 邊緣 AI SoC",
    usLinkage: "連動高通 (QCOM)、輝達 (NVDA) 車用平台與全球手機晶片景氣",
  },
  "3017": {
    code: "3017",
    name: "奇鋐",
    sector: "AI 伺服器液冷散熱",
    usLinkage: "連動輝達 (NVDA) 液冷散熱架構與美系資料中心建置進度",
  },
  "3711": {
    code: "3711",
    name: "日月光投控",
    sector: "半導體先進封裝測試",
    usLinkage: "連動台積電 (2330.TW) CoWoS 委外封測外溢效應與費城半導體 (^SOX)",
  },
  "2308": {
    code: "2308",
    name: "台達電",
    sector: "AI 資料中心電源管理與 BBU",
    usLinkage: "連動北美 AI 資料中心電力基礎設施與電動車電源需求",
  },
  "2303": {
    code: "2303",
    name: "聯電",
    sector: "成熟製程晶圓代工",
    usLinkage: "連動車用／工控晶片庫存週期與美國半導體供應鏈政策",
  },
  "5347": {
    code: "5347",
    name: "世界先進",
    sector: "8 吋特殊成熟製程代工",
    usLinkage: "連動歐美 IDM 客戶非中產能轉單與電源管理 IC 需求",
  },
  "2603": {
    code: "2603",
    name: "長榮",
    sector: "貨櫃海運",
    usLinkage: "連動上海出口集裝箱運價指數 (SCFI) 與歐美終端補庫存節奏",
  },
  "2609": {
    code: "2609",
    name: "陽明",
    sector: "貨櫃海運",
    usLinkage: "連動歐美航線現貨運價波動與全球貿易量指標",
  },
  "6669": {
    code: "6669",
    name: "緯穎",
    sector: "雲端資料中心伺服器",
    usLinkage: "高度連動 Meta、Microsoft 等美系雲端大廠 ASIC 與 AI 伺服器資本支出",
  },
  "8299": {
    code: "8299",
    name: "群聯",
    sector: "NAND Flash 控制晶片",
    usLinkage: "連動美光 (MU)、威騰電子 (WDC) 記憶體報價與 AI SSD 需求",
  },
  "2408": {
    code: "2408",
    name: "南亞科",
    sector: "DRAM 記憶體製造",
    usLinkage: "連動美光 (MU) 財測與全球標準型 DRAM 合約價週期",
  },
};

export const POPULAR_STOCK_CODES = [
  "2330",
  "2317",
  "2382",
  "2454",
  "3017",
  "3711",
  "2308",
  "2303",
  "2603",
];

/** 判斷標籤是否為 4 碼台股個股代號 */
export function isTaiwanStockCode(tag: string): boolean {
  return /^\d{4}$/.test(tag.trim());
}

/** 取得標準化顯示名稱，例如「台積電 (2330.TW)」或「個股 (2330.TW)」 */
export function getStockDisplayName(code: string): string {
  const clean = code.trim().toUpperCase();
  const entity = TAIWAN_STOCK_MAP[clean];
  if (entity) {
    return `${entity.name} (${entity.code}.TW)`;
  }
  return `台股代號 ${clean} (${clean}.TW)`;
}
