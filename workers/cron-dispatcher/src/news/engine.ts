/**
 * TW-jin1010 — Phase 2 Step 2.3：Cloudflare Worker Edge 即時新聞主引擎
 *
 * 執行預算（單次每 2 分鐘觸發）：
 * - 分片 RSS（6~9 站，48 KB 串流截斷）+ 盤中 MOPS 快速通道（2 站）
 * - Supabase 查詢去重（2 次）+ Gemini REST（最多 1 次）+ Upsert（1 次）+ Revalidate（1 次）
 * - 總 Subrequests <= 16（遠低於 Free Tier 50 上限）、CPU 解析耗時 ~1~3 ms（遠低於 10 ms 上限）
 */

import {
  buildFallbackRows,
  deduplicateAndScoreCandidates,
  enforceComplianceText,
  isSimilarTitle,
  makeHashId,
  slugifyAscii,
  type EnrichedCandidate,
  type FlashNewsRow,
} from "./dedup-scorer";
import { fetchNewsShard, selectShardSources } from "./fetcher";
import { rewriteBatchWithGeminiRest } from "./gemini";
import { fetchMopsFastLaneRows, shouldRunMopsFastLane } from "./mops-fastlane";
import {
  checkTradingDeadmanSwitch,
  fetchPendingAiRows,
  fetchRecentDedupeState,
  patchPendingAiRow,
  triggerVercelRevalidate,
  upsertFlashNews,
  type EdgeNewsSecrets,
} from "./supabase";

export type NewsEngineMode = "github_actions" | "dry_run" | "worker";

export interface EdgeNewsCycleReport {
  mode: NewsEngineMode;
  shardId: string;
  activeSources: number;
  subrequests: number;
  totalBytes: number;
  wallMs: number;
  cpuParseMs: number;
  rawItems: number;
  layer1HashDupes: number;
  layer2SimDupes: number;
  selectedForAi: number;
  mopsFastLaneWritten: number;
  newsWritten: number;
  backfilledCount: number;
  usedFallback: boolean;
  geminiModelUsed: string | null;
  revalidated: boolean;
  deadmanStale: boolean;
}

const TW_OFFSET_MS = 8 * 60 * 60 * 1000;
const MAX_CANDIDATES_FOR_AI = 6;
const MAX_UPLOAD_PER_RUN = 5;

function getTaiwanYmd(nowMs: number): string {
  const tw = new Date(nowMs + TW_OFFSET_MS);
  return `${tw.getUTCFullYear()}-${String(tw.getUTCMonth() + 1).padStart(2, "0")}-${String(tw.getUTCDate()).padStart(2, "0")}`;
}

function getTaiwanMinute(nowMs: number): number {
  return new Date(nowMs + TW_OFFSET_MS).getUTCMinutes();
}

function mergeTags(
  stockCodes: string[],
  themeTags: string[],
  forcedTags: string[],
  baseStockCode?: string
): string[] {
  const merged: string[] = [];
  for (const raw of [baseStockCode ?? "", ...stockCodes, ...forcedTags, ...themeTags]) {
    const clean = raw.trim();
    if (clean && !merged.includes(clean)) merged.push(clean);
  }
  return merged.slice(0, 8);
}

async function runPendingAiBackfill(
  env: EdgeNewsSecrets,
  todayYmd: string
): Promise<{ backfilled: number; subrequests: number; modelUsed: string | null }> {
  const geminiKey = (env.GEMINI_API_KEY || "").trim();
  if (!geminiKey) return { backfilled: 0, subrequests: 0, modelUsed: null };

  const pending = await fetchPendingAiRows(env, 4);
  let subrequests = pending.subrequests;
  if (pending.rows.length === 0) {
    return { backfilled: 0, subrequests, modelUsed: null };
  }

  const candidates: EnrichedCandidate[] = pending.rows.map((r) => ({
    hashId: r.hash_id,
    title: r.title,
    link: r.source_url || "",
    summary: (r.content || "").slice(0, 120),
    publishedAtIso: r.published_at,
    sourceName: r.source_name || "市場整理",
    layer: "補跑佇列",
    hintCategory:
      r.category === "us_market" ||
      r.category === "macro" ||
      r.category === "mops" ||
      r.category === "industry"
        ? r.category
        : "tw_stock",
    forcedTags: [],
    resonanceCount: 1,
    priorityScore: 5,
  }));

  const ai = await rewriteBatchWithGeminiRest(geminiKey, candidates, [], todayYmd);
  if (!ai) return { backfilled: 0, subrequests: subrequests + 1, modelUsed: null };
  subrequests += ai.subrequests;

  let backfilled = 0;
  for (const rw of ai.items) {
    if (rw.index < 0 || rw.index >= pending.rows.length) continue;
    const target = pending.rows[rw.index];
    const tags = mergeTags(rw.stock_codes, rw.theme_tags, []);
    const ok = await patchPendingAiRow(env, target.id, {
      title: enforceComplianceText(rw.title || target.title),
      content: enforceComplianceText(rw.content || target.content),
      tw_impact: enforceComplianceText(rw.tw_impact),
      importance: rw.importance,
      sentiment: rw.sentiment,
      sentiment_score: rw.sentiment_score,
      tags,
      ai_status: "completed",
    });
    subrequests += 1;
    if (ok) backfilled += 1;
  }

  return { backfilled, subrequests, modelUsed: ai.modelUsed };
}

export async function runEdgeNewsCycle(
  env: EdgeNewsSecrets,
  nowMs: number,
  options: { mode: NewsEngineMode }
): Promise<EdgeNewsCycleReport> {
  const wallStart = performance.now();
  const isDryRun = options.mode !== "worker";
  const todayYmd = getTaiwanYmd(nowMs);

  // 1. 分片抓取 RSS（<=10 站，48 KB 串流截斷）
  const { shardId, sources } = selectShardSources(nowMs, "auto");
  const shard = await fetchNewsShard(sources, shardId, { nowMs });
  let subrequests = shard.subrequests;

  // 2. 預計算 hash 並查詢 Supabase 近期去重狀態（dry_run 時若有設定 Supabase 亦僅做唯讀查詢）
  const preHashes = await Promise.all(shard.items.map((it) => makeHashId(it.link, it.title)));
  const dedupeState = await fetchRecentDedupeState(env, preHashes, nowMs);
  subrequests += dedupeState.subrequests;

  // 3. 盤中 MOPS 0 秒快速通道（先寫入 pending_ai 立即觸發前端響鈴）
  let mopsFastLaneWritten = 0;
  if (shouldRunMopsFastLane(nowMs)) {
    const mops = await fetchMopsFastLaneRows(nowMs, dedupeState.existingHashes, 3);
    subrequests += mops.subrequests;
    if (mops.rows.length > 0) {
      if (isDryRun) {
        mopsFastLaneWritten = mops.rows.length;
      } else {
        const up = await upsertFlashNews(env, mops.rows);
        subrequests += up.subrequests;
        mopsFastLaneWritten = up.written;
      }
      for (const r of mops.rows) {
        dedupeState.existingHashes.add(r.hash_id);
        dedupeState.recentTitles.push(r.title);
      }
    }
  }

  // 4. 雙層去重 + 跨來源共鳴預打分（Top 6）
  const { selected, stats: dedupStats } = await deduplicateAndScoreCandidates(shard.items, {
    existingHashes: dedupeState.existingHashes,
    existingTitles: dedupeState.recentTitles,
    limit: MAX_CANDIDATES_FOR_AI,
    maxPerSource: 2,
    nowMs,
  });

  let newsWritten = 0;
  let backfilledCount = 0;
  let usedFallback = false;
  let geminiModelUsed: string | null = null;
  let revalidated = false;
  let deadmanStale = false;

  // 5. 若無新候選：worker 模式順便做輕量 pending_ai 補跑（不超過 1 次 Gemini 呼叫）
  if (selected.length === 0) {
    if (!isDryRun) {
      const bf = await runPendingAiBackfill(env, todayYmd);
      backfilledCount = bf.backfilled;
      subrequests += bf.subrequests;
      geminiModelUsed = bf.modelUsed;
      if (mopsFastLaneWritten > 0 || backfilledCount > 0) {
        const rv = await triggerVercelRevalidate(env);
        subrequests += rv.status > 0 ? 1 : 0;
        revalidated = rv.ok;
      }
    }
  } else if (!isDryRun) {
    // 6. worker 正式模式：呼叫 Gemini REST Batch，遇 429/超時降級為本地規則 pending_ai
    const geminiKey = (env.GEMINI_API_KEY || "").trim();
    const ai = geminiKey
      ? await rewriteBatchWithGeminiRest(
          geminiKey,
          selected,
          dedupeState.recentTitles,
          todayYmd
        )
      : null;

    if (ai) {
      subrequests += ai.subrequests;
      geminiModelUsed = ai.modelUsed;

      const acceptedTitles = [...dedupeState.recentTitles];
      const usedSlugs = new Set<string>();
      const rowsToInsert: FlashNewsRow[] = [];

      for (const rw of ai.items) {
        if (rw.skip || rw.index < 0 || rw.index >= selected.length) continue;
        const cleanTitle = enforceComplianceText(rw.title);
        if (!cleanTitle) continue;
        if (acceptedTitles.some((t) => isSimilarTitle(cleanTitle, t))) continue;
        acceptedTitles.push(cleanTitle);

        const raw = selected[rw.index];
        const importance = raw.forcedImportance ?? rw.importance;
        let slug: string | null = null;
        if (importance >= 4) {
          const base = slugifyAscii(rw.slug || "", todayYmd, raw.hashId);
          let candidate = `${base}-${raw.hashId.slice(0, 6)}`;
          if (usedSlugs.has(candidate)) candidate = `${base}-${raw.hashId.slice(0, 10)}`;
          usedSlugs.add(candidate);
          slug = candidate;
        }

        const category =
          raw.hintCategory === "mops"
            ? "mops"
            : raw.layer === "政府政策"
              ? "macro"
              : rw.category;

        rowsToInsert.push({
          hash_id: raw.hashId,
          published_at: raw.publishedAtIso,
          title: cleanTitle,
          content: enforceComplianceText(rw.content || raw.summary),
          tw_impact: enforceComplianceText(rw.tw_impact),
          importance,
          sentiment: rw.sentiment,
          sentiment_score: rw.sentiment_score,
          tags: mergeTags(rw.stock_codes, rw.theme_tags, raw.forcedTags, raw.stockCode),
          category,
          source_name: (rw.source_name || raw.sourceName).trim() || raw.sourceName,
          source_url: raw.link,
          slug,
          ai_status: "completed",
        });
      }

      rowsToInsert.sort((a, b) =>
        b.importance !== a.importance
          ? b.importance - a.importance
          : b.published_at.localeCompare(a.published_at)
      );
      const finalRows = rowsToInsert.slice(0, MAX_UPLOAD_PER_RUN);
      if (finalRows.length > 0) {
        const up = await upsertFlashNews(env, finalRows);
        subrequests += up.subrequests;
        newsWritten = up.written;
      }
    } else {
      usedFallback = true;
      const fallbackRows = buildFallbackRows(selected, MAX_UPLOAD_PER_RUN);
      if (fallbackRows.length > 0) {
        const up = await upsertFlashNews(env, fallbackRows);
        subrequests += up.subrequests;
        newsWritten = up.written;
      }
    }

    if (newsWritten > 0 || mopsFastLaneWritten > 0) {
      const rv = await triggerVercelRevalidate(env);
      subrequests += rv.status > 0 ? 1 : 0;
      revalidated = rv.ok;
    }
  }

  // 7. 盤中每 10 分鐘執行一次 Dead-Man's Switch 檢查（台灣 09:00–13:30）
  if (getTaiwanMinute(nowMs) % 10 < 2) {
    const dm = await checkTradingDeadmanSwitch(env, nowMs, {
      thresholdMinutes: 15,
      dryRun: isDryRun,
    });
    deadmanStale = dm.stale;
    if (dm.checked) subrequests += 1;
  }

  return {
    mode: options.mode,
    shardId,
    activeSources: shard.activeSources,
    subrequests,
    totalBytes: shard.totalBytes,
    wallMs: Math.round((performance.now() - wallStart) * 100) / 100,
    cpuParseMs: shard.cpuParseMs,
    rawItems: shard.items.length,
    layer1HashDupes: dedupStats.layer1HashDupes,
    layer2SimDupes: dedupStats.layer2SimDupes,
    selectedForAi: selected.length,
    mopsFastLaneWritten,
    newsWritten,
    backfilledCount,
    usedFallback,
    geminiModelUsed,
    revalidated,
    deadmanStale,
  };
}
