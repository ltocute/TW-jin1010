/**
 * 台灣時區 (Asia/Taipei, UTC+8) 時間格式化工具
 * 使用固定 UTC+8 偏移計算，確保 Server (UTC) 與 Client (Browser) 輸出 100% 一致，杜絕 Hydration Mismatch
 */

const WEEKDAYS = ["日", "一", "二", "三", "四", "五", "六"];

function toTaiwanParts(isoString: string) {
  const date = new Date(isoString);
  const twMs = date.getTime() + 8 * 60 * 60 * 1000;
  const tw = new Date(twMs);

  const year = tw.getUTCFullYear();
  const month = String(tw.getUTCMonth() + 1).padStart(2, "0");
  const day = String(tw.getUTCDate()).padStart(2, "0");
  const hours = String(tw.getUTCHours()).padStart(2, "0");
  const minutes = String(tw.getUTCMinutes()).padStart(2, "0");
  const weekday = WEEKDAYS[tw.getUTCDay()];

  return {
    year,
    month,
    day,
    hours,
    minutes,
    weekday,
    dateKey: `${year}-${month}-${day}`,
  };
}

/** 格式化為台灣時間 HH:mm (例如 12:32) */
export function formatTaiwanTime(isoString: string): string {
  const { hours, minutes } = toTaiwanParts(isoString);
  return `${hours}:${minutes}`;
}

/** 格式化為台灣日期 MM/DD (週X) */
export function formatTaiwanDateLabel(isoString: string): string {
  const { month, day, weekday } = toTaiwanParts(isoString);
  return `${month}/${day} (週${weekday})`;
}

/** 格式化為台灣日期與時間 MM/DD HH:mm */
export function formatTaiwanDateTime(isoString: string): string {
  const { month, day, hours, minutes } = toTaiwanParts(isoString);
  return `${month}/${day} ${hours}:${minutes}`;
}

/** 取得該時間對應的台灣日期鍵 YYYY-MM-DD */
export function getTaiwanDateKey(isoString: string): string {
  return toTaiwanParts(isoString).dateKey;
}

/** 取得目前時間對應的台灣日期鍵 YYYY-MM-DD（可指定加減天數） */
export function getCurrentTaiwanDateKey(offsetDays = 0, nowMs = Date.now()): string {
  const tw = new Date(nowMs + 8 * 60 * 60 * 1000 + offsetDays * 86400000);
  const year = tw.getUTCFullYear();
  const month = String(tw.getUTCMonth() + 1).padStart(2, "0");
  const day = String(tw.getUTCDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

/** 判斷目標日期是否位於本週（台灣時區週一至週日） */
export function isInCurrentTaiwanWeek(isoString: string, nowMs = Date.now()): boolean {
  const nowTw = new Date(nowMs + 8 * 60 * 60 * 1000);
  const dayOfWeek = nowTw.getUTCDay(); // 0 = Sun, 1 = Mon ...
  const diffToMonday = dayOfWeek === 0 ? -6 : 1 - dayOfWeek;

  const monday = new Date(nowTw);
  monday.setUTCDate(nowTw.getUTCDate() + diffToMonday);
  monday.setUTCHours(0, 0, 0, 0);

  const sunday = new Date(monday);
  sunday.setUTCDate(monday.getUTCDate() + 6);
  sunday.setUTCHours(23, 59, 59, 999);

  const targetTwMs = new Date(isoString).getTime() + 8 * 60 * 60 * 1000;
  return targetTwMs >= monday.getTime() && targetTwMs <= sunday.getTime();
}

/** 格式化價格數字（依數值大小自動調整小數位數與千分位） */
export function formatTickerPrice(symbol: string, price: number): string {
  if (symbol === "TWD=X") {
    return price.toFixed(3);
  }
  return price.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}
