"use client";

import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useTransition,
} from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  AlertCircle,
  ArrowUpRight,
  Database,
  ExternalLink,
  FileText,
  Flame,
  Hash,
  Pause,
  Play,
  RefreshCw,
  Search,
  Sparkles,
  Star,
  TrendingDown,
  TrendingUp,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { AdSlot } from "@/components/AdSlot";
import { TodayCalendarCard } from "@/components/TodayCalendarCard";
import { COMPLIANCE_DISCLAIMER } from "@/data/mock-data";
import { formatTaiwanDateLabel, formatTaiwanTime } from "@/lib/formatters";
import { playNewsAlertSound, unlockAudioContext } from "@/lib/sound";
import { isTaiwanStockCode } from "@/lib/stocks";
import { getBrowserSupabaseClient } from "@/lib/supabase-browser";
import type {
  DailyReport,
  EconomicEvent,
  FlashNews,
  FlashNewsCategory,
  FlashNewsSentiment,
} from "@/types/database";

interface HomeTerminalProps {
  initialNews: FlashNews[];
  events: EconomicEvent[];
  reports: DailyReport[];
  todayKey: string;
  isConfigured: boolean;
}

type CategoryFilter = "all" | FlashNewsCategory;

const CATEGORY_TABS: { key: CategoryFilter; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "us_market", label: "美股連動" },
  { key: "mops", label: "台股重訊" },
  { key: "tw_stock", label: "台股盤況" },
  { key: "macro", label: "總經／政策" },
  { key: "industry", label: "產業" },
];

const CATEGORY_LABEL_MAP: Record<FlashNewsCategory, string> = {
  us_market: "美股連動",
  tw_stock: "台股盤況",
  macro: "總經／政策",
  mops: "台股重訊",
  industry: "產業動態",
};

function renderSentimentBadge(sentiment: FlashNewsSentiment | null) {
  if (sentiment === "bullish") {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-red-50 px-2 py-0.5 text-[11px] font-bold text-[#DC2626] ring-1 ring-red-200">
        <TrendingUp className="h-3 w-3" />
        台股連動：偏多解讀
      </span>
    );
  }
  if (sentiment === "bearish") {
    return (
      <span className="inline-flex items-center gap-1 rounded-md bg-green-50 px-2 py-0.5 text-[11px] font-bold text-[#16A34A] ring-1 ring-green-200">
        <TrendingDown className="h-3 w-3" />
        台股連動：偏空留意
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-700 ring-1 ring-slate-200">
      <Sparkles className="h-3 w-3" />
      台股連動：中性觀察
    </span>
  );
}

const SOUND_PREF_KEY = "tw_jin10_sound_enabled";

export function HomeTerminal({
  initialNews,
  events,
  reports,
  todayKey,
  isConfigured,
}: HomeTerminalProps) {
  const router = useRouter();
  const [isRefreshing, startRefreshTransition] = useTransition();
  const [newsList, setNewsList] = useState<FlashNews[]>(initialNews);
  const [eventsList, setEventsList] = useState<EconomicEvent[]>(events);
  const [reportsList, setReportsList] = useState<DailyReport[]>(reports);
  const [autoSync, setAutoSync] = useState(true);
  const [countdown, setCountdown] = useState(60);
  const [soundEnabled, setSoundEnabled] = useState(true);
  const [isRealtimeLive, setIsRealtimeLive] = useState(false);
  const [recentNewIds, setRecentNewIds] = useState<string[]>([]);

  const soundEnabledRef = useRef(true);
  const seenIdsRef = useRef<Set<string>>(
    new Set(initialNews.map((item) => item.id))
  );

  const [selectedCategory, setSelectedCategory] =
    useState<CategoryFilter>("all");
  const [onlyImportant, setOnlyImportant] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [activeTag, setActiveTag] = useState<string | null>(null);

  // 同步 soundEnabledRef 供 Realtime callback 讀取最新狀態
  useEffect(() => {
    soundEnabledRef.current = soundEnabled;
  }, [soundEnabled]);

  // 掛載後讀取使用者先前儲存的提醒聲開關，並於首次互動解鎖瀏覽器 AudioContext
  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(SOUND_PREF_KEY);
      if (saved === "0") {
        setSoundEnabled(false);
        soundEnabledRef.current = false;
      }
    } catch {
      // 無痕模式等情況略過
    }

    const handleFirstInteract = () => {
      unlockAudioContext();
    };
    window.addEventListener("pointerdown", handleFirstInteract, { once: true });
    window.addEventListener("keydown", handleFirstInteract, { once: true });
    return () => {
      window.removeEventListener("pointerdown", handleFirstInteract);
      window.removeEventListener("keydown", handleFirstInteract);
    };
  }, []);

  const toggleSound = useCallback(() => {
    unlockAudioContext();
    setSoundEnabled((prev) => {
      const next = !prev;
      soundEnabledRef.current = next;
      try {
        window.localStorage.setItem(SOUND_PREF_KEY, next ? "1" : "0");
      } catch {
        // 靜默略過
      }
      if (next) {
        // 開啟時試播一聲輕提醒音，讓使用者立即確認音效正常
        playNewsAlertSound(false);
      }
      return next;
    });
  }, []);

  const markNewArrival = useCallback((arrivedItems: FlashNews[]) => {
    if (arrivedItems.length === 0) return;
    const ids = arrivedItems.map((item) => item.id);
    const hasImportant = arrivedItems.some((item) => item.importance >= 4);

    if (soundEnabledRef.current) {
      playNewsAlertSound(hasImportant);
    }

    setRecentNewIds((prev) => Array.from(new Set([...ids, ...prev])).slice(0, 20));
    window.setTimeout(() => {
      setRecentNewIds((prev) => prev.filter((id) => !ids.includes(id)));
    }, 20000);
  }, []);

  // 同步外部 SSR props（手動刷新或 ISR 更新時安全合併，避免舊快取洗掉 Realtime 剛推播的新快訊）
  useEffect(() => {
    const newlyArrived = initialNews.filter(
      (item) => !seenIdsRef.current.has(item.id)
    );
    if (newlyArrived.length > 0) {
      for (const item of newlyArrived) {
        seenIdsRef.current.add(item.id);
      }
      markNewArrival(newlyArrived);
    }
    setNewsList((prev) => {
      const byId = new Map<string, FlashNews>();
      for (const item of prev) byId.set(item.id, item);
      for (const item of initialNews) byId.set(item.id, item);
      return Array.from(byId.values())
        .sort(
          (a, b) =>
            new Date(b.published_at).getTime() -
            new Date(a.published_at).getTime()
        )
        .slice(0, 80);
    });
  }, [initialNews, markNewArrival]);

  useEffect(() => {
    setEventsList(events);
  }, [events]);

  useEffect(() => {
    setReportsList(reports);
  }, [reports]);

  const triggerRefresh = useCallback(() => {
    setCountdown(60);
    startRefreshTransition(() => {
      router.refresh();
    });
  }, [router]);

  // Supabase Realtime 即時訂閱：直接以 payload 更新 React state，零額外 Vercel RSC／Supabase 查詢
  useEffect(() => {
    if (!isConfigured || !autoSync) {
      setIsRealtimeLive(false);
      return;
    }

    const client = getBrowserSupabaseClient();
    if (!client) return;

    const channel = client
      .channel("tw-jin10-realtime-live")
      .on(
        "postgres_changes",
        { event: "INSERT", schema: "public", table: "flash_news" },
        (payload) => {
          const incoming = payload.new as FlashNews;
          if (!incoming || !incoming.id) return;
          const normalized: FlashNews = {
            ...incoming,
            tags: Array.isArray(incoming.tags) ? incoming.tags : [],
          };

          if (!seenIdsRef.current.has(normalized.id)) {
            seenIdsRef.current.add(normalized.id);
            setNewsList((prev) => {
              if (prev.some((n) => n.id === normalized.id)) return prev;
              return [normalized, ...prev].slice(0, 80);
            });
            markNewArrival([normalized]);
          }
        }
      )
      .on(
        "postgres_changes",
        { event: "UPDATE", schema: "public", table: "flash_news" },
        (payload) => {
          const updated = payload.new as FlashNews;
          if (!updated || !updated.id) return;
          const normalized: FlashNews = {
            ...updated,
            tags: Array.isArray(updated.tags) ? updated.tags : [],
          };
          setNewsList((prev) =>
            prev.map((n) => (n.id === normalized.id ? normalized : n))
          );
        }
      )
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "economic_events" },
        (payload) => {
          const row = payload.new as EconomicEvent | undefined;
          if (!row || !row.id) return;
          setEventsList((prev) => {
            const exists = prev.some((e) => e.id === row.id);
            const next = exists
              ? prev.map((e) => (e.id === row.id ? row : e))
              : [...prev, row];
            return [...next].sort(
              (a, b) =>
                new Date(a.event_time).getTime() -
                new Date(b.event_time).getTime()
            );
          });
        }
      )
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "daily_reports" },
        (payload) => {
          const row = payload.new as Partial<DailyReport> | undefined;
          if (!row || !row.id || !row.slug) return;
          const normalized: DailyReport = {
            id: String(row.id),
            slug: String(row.slug),
            report_type:
              row.report_type === "pre_market" ? "pre_market" : "post_market",
            title: String(row.title ?? ""),
            summary_bullets: Array.isArray(row.summary_bullets)
              ? row.summary_bullets.map(String)
              : [],
            content_md: String(row.content_md ?? ""),
            published_at: String(row.published_at ?? new Date().toISOString()),
          };
          setReportsList((prev) => {
            const exists = prev.some((r) => r.id === normalized.id);
            const next = exists
              ? prev.map((r) => (r.id === normalized.id ? normalized : r))
              : [normalized, ...prev];
            return [...next]
              .sort(
                (a, b) =>
                  new Date(b.published_at).getTime() -
                  new Date(a.published_at).getTime()
              )
              .slice(0, 4);
          });
        }
      )
      .subscribe((status) => {
        setIsRealtimeLive(status === "SUBSCRIBED");
      });

    return () => {
      setIsRealtimeLive(false);
      client.removeChannel(channel);
    };
  }, [isConfigured, autoSync, markNewArrival]);

  // 僅在 Realtime 未連線時啟用 60 秒備援輪詢；Realtime 連線中零額外伺服器輪詢
  useEffect(() => {
    if (!autoSync || isRealtimeLive) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      setCountdown((prev) => {
        if (prev <= 1) {
          startRefreshTransition(() => {
            router.refresh();
          });
          return 60;
        }
        return prev - 1;
      });
    }, 1000);
    return () => window.clearInterval(timer);
  }, [autoSync, isRealtimeLive, router]);

  // 統計熱門連動標籤（依出現次數排序，取前 12 個）
  const popularTags = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of newsList) {
      for (const tag of item.tags) {
        counts.set(tag, (counts.get(tag) ?? 0) + 1);
      }
    }
    return Array.from(counts.entries())
      .sort((a, b) => b[1] - a[1])
      .slice(0, 12);
  }, [newsList]);

  // 重要標紅快訊總數
  const importantCount = useMemo(
    () => newsList.filter((n) => n.importance >= 4).length,
    [newsList]
  );

  // 多條件即時篩選
  const filteredNews = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();

    return newsList.filter((item) => {
      if (selectedCategory !== "all" && item.category !== selectedCategory) {
        return false;
      }
      if (onlyImportant && item.importance < 4) {
        return false;
      }
      if (activeTag && !item.tags.includes(activeTag)) {
        return false;
      }
      if (q) {
        const inTitle = item.title.toLowerCase().includes(q);
        const inContent = item.content.toLowerCase().includes(q);
        const inImpact = item.tw_impact?.toLowerCase().includes(q) ?? false;
        const inTags = item.tags.some((t) => t.toLowerCase().includes(q));
        if (!inTitle && !inContent && !inImpact && !inTags) {
          return false;
        }
      }
      return true;
    });
  }, [newsList, selectedCategory, onlyImportant, activeTag, searchQuery]);

  const handleTagClick = (tag: string) => {
    setActiveTag((prev) => (prev === tag ? null : tag));
  };

  const resetAllFilters = () => {
    setSelectedCategory("all");
    setOnlyImportant(false);
    setSearchQuery("");
    setActiveTag(null);
  };

  const latestDateLabel =
    newsList.length > 0
      ? formatTaiwanDateLabel(newsList[0].published_at)
      : todayKey;

  return (
    <div className="mx-auto max-w-7xl px-3 py-5 sm:px-6">
      {/* Desktop 2:1 雙欄 (8:4) / Mobile 單欄 */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* ================================================================ */}
        {/* 主欄（左側 2/3）：篩選工具列 + 金十風格即時快訊時間軸 */}
        {/* ================================================================ */}
        <div className="lg:col-span-8">
          {/* 快速篩選工具列 */}
          <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-2xs sm:p-4">
            {/* 第一排：分類 Tabs + 只看重要標紅 Toggle */}
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div
                role="tablist"
                aria-label="快訊分類篩選"
                className="flex items-center gap-1 overflow-x-auto pb-1 sm:pb-0"
              >
                {CATEGORY_TABS.map((tab) => {
                  const isActive = selectedCategory === tab.key;
                  return (
                    <button
                      key={tab.key}
                      type="button"
                      role="tab"
                      aria-selected={isActive}
                      onClick={() => setSelectedCategory(tab.key)}
                      className={`shrink-0 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                        isActive
                          ? "bg-[#0F172A] text-white shadow-2xs"
                          : "bg-slate-100/80 text-slate-600 hover:bg-slate-200/70 hover:text-[#0F172A]"
                      }`}
                    >
                      {tab.label}
                    </button>
                  );
                })}
              </div>

              {/* 「只看重要標紅」Toggle 開關 */}
              <button
                type="button"
                role="switch"
                aria-checked={onlyImportant}
                onClick={() => setOnlyImportant((prev) => !prev)}
                className={`inline-flex shrink-0 items-center justify-between gap-2 rounded-lg border px-3 py-1.5 text-xs font-bold transition sm:justify-center ${
                  onlyImportant
                    ? "border-[#DC2626] bg-red-50 text-[#DC2626]"
                    : "border-slate-200 bg-[#F8FAFC] text-slate-700 hover:border-red-200 hover:text-[#DC2626]"
                }`}
              >
                <span className="inline-flex items-center gap-1.5">
                  <Flame
                    className={`h-3.5 w-3.5 ${
                      onlyImportant
                        ? "fill-[#DC2626] text-[#DC2626]"
                        : "text-[#DC2626]"
                    }`}
                  />
                  只看重要標紅 ({importantCount})
                </span>
                <span
                  className={`inline-flex h-4 w-7 items-center rounded-full p-0.5 transition ${
                    onlyImportant ? "bg-[#DC2626]" : "bg-slate-300"
                  }`}
                >
                  <span
                    className={`h-3 w-3 rounded-full bg-white shadow-2xs transition-transform ${
                      onlyImportant ? "translate-x-3" : "translate-x-0"
                    }`}
                  />
                </span>
              </button>
            </div>

            {/* 第二排：關鍵字／個股代號搜尋框 + 已選標籤提示 */}
            <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
              <div className="relative flex-1">
                <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input
                  type="search"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="搜尋關鍵字或個股代號（例如：2330、NVDA、CoWoS、外銷訂單）..."
                  aria-label="搜尋快訊關鍵字或個股代號"
                  className="w-full rounded-lg border border-slate-200 bg-[#F8FAFC] py-2 pr-9 pl-9 text-xs text-[#0F172A] placeholder:text-slate-400 focus:border-[#0F172A] focus:bg-white focus:outline-none sm:text-sm"
                />
                {searchQuery ? (
                  <button
                    type="button"
                    onClick={() => setSearchQuery("")}
                    aria-label="清除搜尋文字"
                    className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:bg-slate-200 hover:text-slate-700"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                ) : null}
              </div>

              {activeTag ? (
                <div className="flex items-center gap-1.5">
                  <span className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-2.5 py-1.5 text-xs font-semibold text-white">
                    <Hash className="h-3 w-3" />
                    {activeTag}
                    <button
                      type="button"
                      onClick={() => setActiveTag(null)}
                      aria-label={`移除標籤 ${activeTag} 篩選`}
                      className="ml-1 rounded-full p-0.5 hover:bg-white/20"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                  {isTaiwanStockCode(activeTag) ? (
                    <Link
                      href={`/stock/${activeTag}`}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-[#0F172A] hover:bg-slate-50"
                    >
                      前往 {activeTag} 專頁
                      <ArrowUpRight className="h-3 w-3" />
                    </Link>
                  ) : null}
                </div>
              ) : null}
            </div>
          </div>

          {/* 時間軸狀態列（含 60 秒前端自動同步倒數與手動刷新） */}
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 px-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-md bg-[#0F172A] px-2.5 py-1 font-mono text-xs font-bold text-white">
                {latestDateLabel}
              </span>
              <span className="text-xs text-slate-500">
                台灣時間 (UTC+8)
              </span>
              <div className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-600">
                {isRealtimeLive ? (
                  <span
                    className="inline-flex items-center gap-1 font-semibold text-emerald-700"
                    title="已建立後端即時推送連線，有新資料立即更新"
                  >
                    <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />
                    即時連線
                  </span>
                ) : null}
                {isRealtimeLive ? (
                  <span className="text-slate-300">|</span>
                ) : null}
                <button
                  type="button"
                  onClick={triggerRefresh}
                  disabled={isRefreshing}
                  title="立即同步最新新聞與指標"
                  className="inline-flex items-center gap-1 font-semibold text-[#0F172A] hover:text-[#DC2626] disabled:opacity-60"
                >
                  <RefreshCw
                    className={`h-3 w-3 ${isRefreshing ? "animate-spin text-[#DC2626]" : ""}`}
                  />
                  <span>
                    {isRefreshing
                      ? "同步中..."
                      : !autoSync
                        ? "已暫停同步"
                        : isRealtimeLive
                          ? "即時推送中"
                          : `${countdown}s 備援同步`}
                  </span>
                </button>
                <span className="text-slate-300">|</span>
                <button
                  type="button"
                  onClick={() => setAutoSync((prev) => !prev)}
                  aria-label={autoSync ? "暫停自動同步" : "恢復自動同步"}
                  title={autoSync ? "暫停自動同步" : "恢復自動同步"}
                  className="inline-flex items-center text-slate-500 hover:text-[#0F172A]"
                >
                  {autoSync ? (
                    <Pause className="h-3 w-3" />
                  ) : (
                    <Play className="h-3 w-3" />
                  )}
                </button>
              </div>

              {/* 新聞更新提醒聲開／關按鍵 */}
              <button
                type="button"
                onClick={toggleSound}
                aria-pressed={soundEnabled}
                aria-label={soundEnabled ? "關閉新聞更新提醒聲" : "開啟新聞更新提醒聲"}
                title={
                  soundEnabled
                    ? "點擊關閉即時新聞提醒聲"
                    : "點擊開啟即時新聞提醒聲（開啟時將試播提示音）"
                }
                className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-semibold transition ${
                  soundEnabled
                    ? "border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100"
                    : "border-slate-200 bg-slate-100 text-slate-500 hover:bg-slate-200 hover:text-[#0F172A]"
                }`}
              >
                {soundEnabled ? (
                  <>
                    <Volume2 className="h-3 w-3 text-amber-600" />
                    <span>提醒聲：開</span>
                  </>
                ) : (
                  <>
                    <VolumeX className="h-3 w-3 text-slate-400" />
                    <span>提醒聲：關</span>
                  </>
                )}
              </button>
            </div>
            <span className="text-xs font-medium text-slate-500">
              共顯示{" "}
              <strong className="text-[#0F172A]">{filteredNews.length}</strong>{" "}
              則新聞
            </span>
          </div>

          {/* 金十風格即時快訊時間軸（含資料庫空白防呆與篩選空白提示） */}
          {newsList.length === 0 ? (
            <div className="mt-3 rounded-xl border border-slate-200 bg-white p-10 text-center">
              <Database className="mx-auto h-9 w-9 text-slate-400" />
              <p className="mt-3 text-sm font-bold text-[#0F172A]">
                {isConfigured
                  ? "目前資料庫尚無即時快訊資料"
                  : "尚未設定 Supabase 連線環境變數"}
              </p>
              <p className="mx-auto mt-1.5 max-w-md text-xs leading-relaxed text-slate-500">
                {isConfigured
                  ? "請執行 scripts/seed_supabase.py 寫入初始測試資料，或等待自動化爬蟲排程寫入最新台美連動快訊。"
                  : "請於 .env.local 設定 NEXT_PUBLIC_SUPABASE_URL 與 NEXT_PUBLIC_SUPABASE_ANON_KEY，並執行 scripts/seed_supabase.py 匯入資料。"}
              </p>
            </div>
          ) : filteredNews.length === 0 ? (
            <div className="mt-3 rounded-xl border border-slate-200 bg-white p-10 text-center">
              <AlertCircle className="mx-auto h-8 w-8 text-slate-400" />
              <p className="mt-2 text-sm font-semibold text-[#0F172A]">
                找不到符合篩選條件的快訊
              </p>
              <p className="mt-1 text-xs text-slate-500">
                請嘗試切換分類、關閉「只看重要標紅」或清除搜尋關鍵字
              </p>
              <button
                type="button"
                onClick={resetAllFilters}
                className="mt-4 inline-flex items-center rounded-lg bg-[#0F172A] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
              >
                重設所有篩選條件
              </button>
            </div>
          ) : (
            <div className="mt-3 rounded-xl border border-slate-200 bg-white p-3 shadow-2xs sm:p-5">
              <ol className="relative space-y-4">
                {filteredNews.map((news, index) => {
                  const isHighImportance = news.importance >= 4;
                  const isNewlyArrived = recentNewIds.includes(news.id);

                  return (
                    <Fragment key={news.id}>
                      <li className="relative flex gap-3 sm:gap-4">
                        {/* 左側台灣時間 HH:mm 與時間軸線 */}
                        <div className="flex w-13 shrink-0 flex-col items-end pt-1 sm:w-15">
                          <time
                            dateTime={news.published_at}
                            className={`font-mono text-xs tabular-nums sm:text-sm ${
                              isHighImportance
                                ? "font-extrabold text-[#DC2626]"
                                : "font-semibold text-slate-500"
                            }`}
                          >
                            {formatTaiwanTime(news.published_at)}
                          </time>
                          <div className="mt-1.5 flex flex-1 flex-col items-center pr-2">
                            <span
                              className={`h-2.5 w-2.5 rounded-full ring-4 ${
                                isHighImportance
                                  ? "bg-[#DC2626] ring-red-100"
                                  : "bg-slate-300 ring-slate-100"
                              }`}
                            />
                            {index < filteredNews.length - 1 ? (
                              <span className="mt-1 w-px flex-1 bg-slate-200" />
                            ) : null}
                          </div>
                        </div>

                        {/* 右側快訊本體卡片 */}
                        <article
                          className={`min-w-0 flex-1 rounded-xl border p-3.5 transition sm:p-4 ${
                            isHighImportance
                              ? "border-red-200 border-l-4 border-l-[#DC2626] bg-red-50/30 shadow-2xs"
                              : "border-slate-200/90 bg-white hover:border-slate-300"
                          }`}
                        >
                          {/* 星等 + 分類 + 來源 */}
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-1.5">
                              {isNewlyArrived ? (
                                <span className="inline-flex items-center rounded bg-emerald-600 px-1.5 py-0.5 text-[10px] font-bold text-white">
                                  新進
                                </span>
                              ) : null}

                              {isHighImportance ? (
                                <span className="inline-flex items-center gap-1 rounded bg-[#DC2626] px-1.5 py-0.5 text-[10px] font-bold text-white">
                                  重點標紅 {news.importance}★
                                </span>
                              ) : null}

                              <div
                                className="inline-flex items-center gap-0.5"
                                aria-label={`重要度 ${news.importance} 顆星`}
                              >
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

                              {news.category ? (
                                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-600">
                                  {CATEGORY_LABEL_MAP[news.category]}
                                </span>
                              ) : null}
                            </div>

                            <div className="flex items-center gap-2">
                              {news.source_name ? (
                                <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                                  {news.source_name}
                                  {news.source_url ? (
                                    <ExternalLink className="h-3 w-3" />
                                  ) : null}
                                </span>
                              ) : null}
                              {news.slug ? (
                                <Link
                                  href={`/news/${news.slug}`}
                                  className="inline-flex items-center gap-0.5 rounded bg-white px-2 py-0.5 text-[11px] font-semibold text-slate-700 ring-1 ring-slate-200 transition hover:bg-[#0F172A] hover:text-white hover:ring-[#0F172A]"
                                >
                                  詳情
                                  <ArrowUpRight className="h-3 w-3" />
                                </Link>
                              ) : null}
                            </div>
                          </div>

                          {/* 快訊標題與內文（4~5 星強制標紅加粗；有 slug 時可點擊進入獨立 SEO 頁） */}
                          <h3
                            className={`mt-2 text-sm leading-snug sm:text-base ${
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
                          </h3>

                          <p
                            className={`mt-1.5 text-xs leading-relaxed sm:text-sm ${
                              isHighImportance
                                ? "font-bold text-[#DC2626]/95"
                                : "text-slate-700"
                            }`}
                          >
                            {news.content}
                          </p>

                          {/* 台股影響提示框 + 法定強制免責聲明 */}
                          {news.tw_impact ? (
                            <div className="mt-3 rounded-lg border border-slate-200/90 bg-[#F8FAFC] p-3">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                {renderSentimentBadge(news.sentiment)}
                                <span className="text-[10px] font-medium text-slate-400">
                                  AI 台美供應鏈連動解讀
                                </span>
                              </div>
                              <p className="mt-1.5 text-xs font-medium leading-relaxed text-[#0F172A]">
                                {news.tw_impact}
                              </p>
                              <p className="mt-2 border-t border-slate-200/80 pt-1.5 text-[10px] leading-normal text-slate-400">
                                {COMPLIANCE_DISCLAIMER}
                              </p>
                            </div>
                          ) : null}

                          {/* 可點擊的連動標籤 Chips（4 碼台股代號支援直接前往 /stock/[code]） */}
                          {news.tags.length > 0 ? (
                            <div className="mt-3 flex flex-wrap items-center gap-1.5">
                              {news.tags.map((tag) => {
                                const isSelected = activeTag === tag;
                                const isStock = isTaiwanStockCode(tag);
                                return (
                                  <span
                                    key={tag}
                                    className="inline-flex items-center"
                                  >
                                    <button
                                      type="button"
                                      onClick={() => handleTagClick(tag)}
                                      className={`inline-flex items-center gap-0.5 px-2.5 py-0.5 text-[11px] font-semibold transition ${
                                        isStock ? "rounded-l-full" : "rounded-full"
                                      } ${
                                        isSelected
                                          ? "bg-[#0F172A] text-white"
                                          : "bg-slate-100 text-slate-600 hover:bg-slate-200 hover:text-[#0F172A]"
                                      }`}
                                    >
                                      <span>#</span>
                                      <span>{tag}</span>
                                    </button>
                                    {isStock ? (
                                      <Link
                                        href={`/stock/${tag}`}
                                        title={`查看 ${tag} 個股連動快訊專頁`}
                                        className="inline-flex items-center rounded-r-full border-l border-slate-200 bg-slate-100 px-1.5 py-0.5 text-[10px] font-bold text-slate-500 transition hover:bg-[#0F172A] hover:text-white"
                                      >
                                        專頁
                                      </Link>
                                    ) : null}
                                  </span>
                                );
                              })}
                            </div>
                          ) : null}
                        </article>
                      </li>

                      {/* AGENTS.md 5.3：快訊流中每 8 則快訊插入 1 個原生廣告位（In-Feed） */}
                      {(index + 1) % 8 === 0 ? (
                        <li aria-label="資訊流贊助廣告分隔">
                          <AdSlot
                            slotId={`home-infeed-${Math.floor((index + 1) / 8)}`}
                            format="in-feed"
                          />
                        </li>
                      ) : null}
                    </Fragment>
                  );
                })}
              </ol>
            </div>
          )}
        </div>

        {/* ================================================================ */}
        {/* 側邊欄（右側 1/3）：今日財經日曆 + 盤前/盤後報告 + 熱門標籤 + Sticky 廣告 */}
        {/* ================================================================ */}
        <aside className="space-y-5 lg:col-span-4">
          {/* 1. 今日重要財經日曆卡片 */}
          <TodayCalendarCard events={eventsList} todayKey={todayKey} />

          {/* 2. 每 6 小時台美政治財金綜合報告卡片 */}
          {reportsList.length > 0 ? (
            <section
              aria-label="每 6 小時綜合報告"
              className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs"
            >
              <div className="flex items-center justify-between border-b border-slate-200 bg-[#F8FAFC] px-4 py-3">
                <div className="flex items-center gap-1.5">
                  <FileText className="h-4 w-4 text-[#0F172A]" />
                  <h2 className="text-sm font-bold text-[#0F172A]">
                    每 6 小時綜合報告
                  </h2>
                </div>
                <span className="text-[11px] text-slate-500">每 6H 自動生成</span>
              </div>
              <ul className="divide-y divide-slate-100 p-2">
                {reportsList.map((report) => {
                  const isComprehensive = report.slug.includes("comprehensive");
                  const badgeText = isComprehensive
                    ? "6H 綜合報告"
                    : report.report_type === "pre_market"
                      ? "盤前早報"
                      : "盤後覆盤";
                  const badgeStyle = isComprehensive
                    ? "bg-red-50 text-[#DC2626] ring-1 ring-red-200"
                    : report.report_type === "pre_market"
                      ? "bg-amber-50 text-amber-800 ring-1 ring-amber-200"
                      : "bg-indigo-50 text-indigo-700 ring-1 ring-indigo-200";
                  return (
                    <li key={report.id}>
                      <Link
                        href={`/reports/${report.slug}`}
                        className="block rounded-lg p-2.5 transition hover:bg-[#F8FAFC]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${badgeStyle}`}
                          >
                            {badgeText}
                          </span>
                          <span className="font-mono text-[11px] text-slate-400">
                            {formatTaiwanDateLabel(report.published_at)}
                          </span>
                        </div>
                        <p className="mt-1.5 text-xs font-bold leading-snug text-[#0F172A]">
                          {report.title}
                        </p>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </section>
          ) : null}

          {/* 3. 熱門連動標籤卡片 */}
          <section
            aria-label="熱門連動標籤"
            className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-1.5">
                <Hash className="h-4 w-4 text-[#0F172A]" />
                <h2 className="text-sm font-bold text-[#0F172A]">
                  熱門連動標籤
                </h2>
              </div>
              {activeTag ? (
                <button
                  type="button"
                  onClick={() => setActiveTag(null)}
                  className="text-xs font-medium text-[#DC2626] hover:underline"
                >
                  清除篩選
                </button>
              ) : null}
            </div>
            <p className="mt-1 text-xs text-slate-500">
              點擊標籤快速過濾台美供應鏈與個股相關快訊
            </p>
            {popularTags.length === 0 ? (
              <p className="mt-3 rounded-lg bg-[#F8FAFC] p-3 text-center text-xs text-slate-400">
                暫無熱門標籤資料
              </p>
            ) : (
              <div className="mt-3 flex flex-wrap gap-1.5">
                {popularTags.map(([tag, count]) => {
                  const isSelected = activeTag === tag;
                  return (
                    <button
                      key={tag}
                      type="button"
                      onClick={() => handleTagClick(tag)}
                      className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold transition ${
                        isSelected
                          ? "bg-[#0F172A] text-white shadow-2xs"
                          : "bg-[#F8FAFC] text-slate-700 ring-1 ring-slate-200 hover:bg-slate-100"
                      }`}
                    >
                      <span>#{tag}</span>
                      <span
                        className={`rounded px-1 text-[10px] ${
                          isSelected
                            ? "bg-white/20 text-white"
                            : "bg-slate-200/80 text-slate-600"
                        }`}
                      >
                        {count}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          {/* 4. Sticky 側欄廣告容器 (Zero CLS min-h-[250px]) */}
          <div className="lg:sticky lg:top-20">
            <AdSlot slotId="home-sidebar-sticky-300x250" format="sidebar" />
          </div>
        </aside>
      </div>
    </div>
  );
}
