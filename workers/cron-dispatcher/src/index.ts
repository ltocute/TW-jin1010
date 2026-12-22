/**
 * 台股戰情 TW-Jin10 — Cloudflare Workers 精準排程觸發器 & Phase 2 Edge 即時新聞引擎
 *
 * 雙 Cron 職責分離（共使用 Free Tier 2/3 個 Cron Triggers）：
 * 1. 每 5 分鐘排程：精準呼叫 GitHub workflow_dispatch 觸發重型排程（tickers / calendar / 6H report；
 *    當 NEWS_ENGINE_MODE != "worker" 時亦維持觸發 sync-news.yml）。
 * 2. 每 2 分鐘排程：執行 Phase 2 Edge 即時新聞引擎（分片 RSS + MOPS 快速通道 + 雙層去重共鳴預打分 +
 *    Gemini REST + Supabase REST + Vercel On-Demand Revalidate）。
 *
 * 灰度切換與秒級回滾開關（vars.NEWS_ENGINE_MODE）：
 * - "github_actions"：關閉 Edge 新聞引擎，完全沿用 GitHub Actions（一鍵回滾）
 * - "dry_run"（預設）：Edge 引擎跑 Shadow 模擬並記錄完整 Traces（不寫 DB），同時維持 GitHub Actions 正常寫入
 * - "worker"：正式由 Edge Worker 接管即時新聞匯集，停止對 sync-news.yml 發送重複觸發
 */

import { runEdgeNewsCycle, type NewsEngineMode } from "./news/engine";
import type { EdgeNewsSecrets } from "./news/supabase";

interface WorkerEnv extends Env, Omit<EdgeNewsSecrets, "SITE_URL"> {
  GITHUB_TOKEN?: string;
}

interface DispatchTarget {
  workflow: string;
  reason: string;
  inputs?: Record<string, string>;
}

export function resolveNewsEngineMode(raw?: string): NewsEngineMode {
  const clean = (raw || "").trim().toLowerCase();
  if (clean === "worker" || clean === "github_actions" || clean === "dry_run") {
    return clean;
  }
  return "dry_run";
}

/**
 * 依據排程觸發的 UTC 時間，決定此刻應立即觸發哪些 GitHub Workflows
 */
export function resolveDispatchTargets(
  scheduledTimeMs: number,
  newsEngineMode: NewsEngineMode = "dry_run"
): DispatchTarget[] {
  const dt = new Date(scheduledTimeMs);
  const utcDay = dt.getUTCDay(); // 0=Sun, 1=Mon ... 5=Fri, 6=Sat
  const utcHour = dt.getUTCHours();
  const utcMinute = Math.floor(dt.getUTCMinutes() / 5) * 5; // 對齊 5 分鐘刻度

  const isWeekday = utcDay >= 1 && utcDay <= 5;
  const isPeakMarketHour =
    isWeekday && ((utcHour >= 0 && utcHour <= 6) || (utcHour >= 12 && utcHour <= 21));
  const isUsMacroPeak = isWeekday && utcHour >= 12 && utcHour <= 19;

  const targets: DispatchTarget[] = [];

  // 1. 台美連動指標 (sync-tickers.yml)：盤中每 5 分鐘、平日離峰每小時整點
  if (isPeakMarketHour) {
    targets.push({ workflow: "sync-tickers.yml", reason: "peak_5m" });
  } else if (isWeekday && utcMinute === 0) {
    targets.push({ workflow: "sync-tickers.yml", reason: "offpeak_60m" });
  }

  // 2. 台美政治財金即時新聞匯集 (sync-news.yml)：
  //    僅在 NEWS_ENGINE_MODE !== "worker" 時由 GitHub Actions 負責；正式切換 worker 後不再重複觸發
  if (newsEngineMode !== "worker") {
    if (isPeakMarketHour && utcMinute % 10 === 0) {
      targets.push({ workflow: "sync-news.yml", reason: "plan_a_peak_10m" });
    } else if (isWeekday && !isPeakMarketHour && (utcMinute === 0 || utcMinute === 30)) {
      targets.push({ workflow: "sync-news.yml", reason: "plan_a_offpeak_30m" });
    } else if (!isWeekday && utcMinute === 0) {
      targets.push({ workflow: "sync-news.yml", reason: "plan_a_weekend_60m" });
    }
  }

  // 3. 台美日財經日曆 (sync-calendar.yml)：
  //    每 2 小時整點跑全量 (all)；美國數據尖峰每 15 分鐘跑總經公佈值 (macro)
  if (utcHour % 2 === 0 && utcMinute === 0) {
    targets.push({
      workflow: "sync-calendar.yml",
      reason: "calendar_all_2h",
      inputs: { scope: "all" },
    });
  } else if (isUsMacroPeak && utcMinute % 15 === 0) {
    targets.push({
      workflow: "sync-calendar.yml",
      reason: "calendar_macro_15m",
      inputs: { scope: "macro" },
    });
  }

  // 4. 每 6 小時台美綜合報告 (generate-reports.yml)：UTC 00/06/12/18 整點
  if (utcHour % 6 === 0 && utcMinute === 0) {
    targets.push({
      workflow: "generate-reports.yml",
      reason: "report_6h",
    });
  }

  return targets;
}

function sanitizeToken(raw?: string): string {
  if (!raw) return "";
  return raw
    .trim()
    .replace(/^Bearer\s+/i, "")
    .replace(/[\r\n\t ]+/g, "");
}

function isValidHeaderToken(token: string): boolean {
  return token.length >= 20 && /^[\x21-\x7E]+$/.test(token);
}

async function dispatchWorkflow(
  env: WorkerEnv,
  target: DispatchTarget,
  cleanToken: string
): Promise<{ workflow: string; reason: string; ok: boolean; status: number }> {
  const url = `https://api.github.com/repos/${env.GITHUB_OWNER}/${env.GITHUB_REPO}/actions/workflows/${target.workflow}/dispatches`;
  const payload: { ref: string; inputs?: Record<string, string> } = {
    ref: env.GITHUB_REF || "main",
  };
  if (target.inputs) {
    payload.inputs = target.inputs;
  }

  const response = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${cleanToken}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "tw-jin10-cron-dispatcher/2.0",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });

  if (response.ok) {
    await response.body?.cancel();
    return {
      workflow: target.workflow,
      reason: target.reason,
      ok: true,
      status: response.status,
    };
  }

  const errSnippet = (await response.text()).slice(0, 300);
  console.error(
    JSON.stringify({
      level: "error",
      event: "workflow_dispatch_failed",
      workflow: target.workflow,
      reason: target.reason,
      status: response.status,
      detail: errSnippet,
    })
  );

  return {
    workflow: target.workflow,
    reason: target.reason,
    ok: false,
    status: response.status,
  };
}

const worker: ExportedHandler<WorkerEnv> = {
  async fetch(request, env): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/" || url.pathname === "/health") {
      const cleanToken = sanitizeToken(env.GITHUB_TOKEN);
      const mode = resolveNewsEngineMode(env.NEWS_ENGINE_MODE);
      return Response.json({
        status: "ok",
        service: "tw-jin10-cron-dispatcher",
        repo: `${env.GITHUB_OWNER}/${env.GITHUB_REPO}`,
        ref: env.GITHUB_REF,
        newsEngineMode: mode,
        tokenConfigured: Boolean(cleanToken),
        tokenFormatValid: isValidHeaderToken(cleanToken),
        tokenPrefixOk:
          cleanToken.startsWith("github_pat_") || cleanToken.startsWith("ghp_"),
        edgeSecretsReady: {
          supabase: Boolean(env.SUPABASE_URL && env.SUPABASE_SERVICE_ROLE_KEY),
          gemini: Boolean(env.GEMINI_API_KEY),
          revalidate: Boolean(env.REVALIDATE_SECRET),
        },
        crons: ["*/5 * * * *", "*/2 * * * *"],
      });
    }
    return Response.json({ error: "Not Found" }, { status: 404 });
  },

  async scheduled(controller, env, ctx): Promise<void> {
    const mode = resolveNewsEngineMode(env.NEWS_ENGINE_MODE);

    // 1. 2 分鐘高頻 Cron：執行 Phase 2 Edge 新聞分片引擎
    if (controller.cron === "*/2 * * * *") {
      if (mode === "github_actions") {
        console.log(
          JSON.stringify({
            level: "info",
            event: "edge_news_skipped",
            reason: "mode_is_github_actions",
          })
        );
        return;
      }

      const edgePromise = (async () => {
        try {
          const report = await runEdgeNewsCycle(env, controller.scheduledTime, { mode });
          console.log(
            JSON.stringify({
              level: "info",
              event: "edge_news_cycle_done",
              scheduledTime: new Date(controller.scheduledTime).toISOString(),
              ...report,
            })
          );
        } catch (err) {
          console.error(
            JSON.stringify({
              level: "error",
              event: "edge_news_cycle_failed",
              mode,
              error: err instanceof Error ? `${err.name}: ${err.message}` : String(err),
            })
          );
        }
      })();

      ctx.waitUntil(edgePromise);
      return;
    }

    // 2. 5 分鐘排程 Cron：派發 GitHub Workflows（tickers / calendar / 6H report；非 worker 模式亦含 sync-news）
    const cleanToken = sanitizeToken(env.GITHUB_TOKEN);
    if (!cleanToken || !isValidHeaderToken(cleanToken)) {
      console.error(
        JSON.stringify({
          level: "error",
          event: "invalid_or_missing_github_token",
          tokenLength: cleanToken.length,
        })
      );
      return;
    }

    const targets = resolveDispatchTargets(controller.scheduledTime, mode);
    if (targets.length === 0) {
      console.log(
        JSON.stringify({
          level: "info",
          event: "cron_noop",
          scheduledTime: new Date(controller.scheduledTime).toISOString(),
        })
      );
      return;
    }

    const runPromise = (async () => {
      const results = await Promise.all(
        targets.map((target) => dispatchWorkflow(env, target, cleanToken))
      );
      console.log(
        JSON.stringify({
          level: "info",
          event: "cron_dispatched",
          newsEngineMode: mode,
          scheduledTime: new Date(controller.scheduledTime).toISOString(),
          results,
        })
      );
    })();

    ctx.waitUntil(runPromise);
  },
};

export default worker;
