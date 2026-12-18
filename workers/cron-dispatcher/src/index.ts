/**
 * 台股戰情 TW-Jin10 — Cloudflare Workers 精準排程觸發器
 *
 * 目的：繞過 GitHub Actions 免費版 schedule (cron) 15~60 分鐘排隊延遲與丟包問題。
 * 運作方式：由單一 Cloudflare Cron Trigger (每 5 分鐘) 依台灣／美股交易時段精準呼叫
 * GitHub workflow_dispatch API，2~5 秒內即時啟動對應的資料同步管線。
 *
 * 機密管理：GITHUB_TOKEN 透過 Cloudflare Secret 注入（僅需 Actions: Read and write 權限）。
 */

interface WorkerEnv extends Env {
  GITHUB_TOKEN?: string;
}

interface DispatchTarget {
  workflow: string;
  reason: string;
  inputs?: Record<string, string>;
}

/**
 * 依據排程觸發的 UTC 時間，決定此刻應立即觸發哪些 GitHub Workflows
 * - 台美盤中活躍期（週一～五）：
 *   台灣 08:00-14:55 (UTC 00:00-06:55) & 台灣 20:00-05:55 (UTC 12:00-21:55)
 * - 平日離峰（週一～五）：
 *   台灣 06:00-07:55 (UTC 22:00-23:55) & 台灣 15:00-19:55 (UTC 07:00-11:55)
 * - 週末（週六、日）：全天
 */
function resolveDispatchTargets(scheduledTimeMs: number): DispatchTarget[] {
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

  // 2. 台美政治財金即時新聞匯集 (sync-news.yml，方案 A)：
  //    盤中每 10 分鐘、平日離峰每 30 分鐘、週末每 60 分鐘
  if (isPeakMarketHour && utcMinute % 10 === 0) {
    targets.push({ workflow: "sync-news.yml", reason: "plan_a_peak_10m" });
  } else if (isWeekday && !isPeakMarketHour && (utcMinute === 0 || utcMinute === 30)) {
    targets.push({ workflow: "sync-news.yml", reason: "plan_a_offpeak_30m" });
  } else if (!isWeekday && utcMinute === 0) {
    targets.push({ workflow: "sync-news.yml", reason: "plan_a_weekend_60m" });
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
  // 僅允許標準可見 ASCII 字元，避免非 ASCII 或換行導致 HTTP 400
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
      "User-Agent": "tw-jin10-cron-dispatcher/1.0",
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

  // 僅讀取前 300 字元錯誤訊息，避免緩衝過大回應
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
      return Response.json({
        status: "ok",
        service: "tw-jin10-cron-dispatcher",
        repo: `${env.GITHUB_OWNER}/${env.GITHUB_REPO}`,
        ref: env.GITHUB_REF,
        tokenConfigured: Boolean(cleanToken),
        tokenFormatValid: isValidHeaderToken(cleanToken),
        tokenPrefixOk:
          cleanToken.startsWith("github_pat_") || cleanToken.startsWith("ghp_"),
        schedule: "*/5 * * * * (Plan A: News 10m peak / 30m off-peak / 60m weekend)",
      });
    }
    return Response.json({ error: "Not Found" }, { status: 404 });
  },

  async scheduled(controller, env, ctx): Promise<void> {
    const cleanToken = sanitizeToken(env.GITHUB_TOKEN);
    if (!cleanToken) {
      console.error(
        JSON.stringify({
          level: "error",
          event: "missing_github_token",
          message: "請於 Cloudflare Worker Secrets 設定 GITHUB_TOKEN (Actions: Read and write)",
        })
      );
      return;
    }

    if (!isValidHeaderToken(cleanToken)) {
      console.error(
        JSON.stringify({
          level: "error",
          event: "invalid_github_token_format",
          tokenLength: cleanToken.length,
          message: "GITHUB_TOKEN 包含非 ASCII 字元或長度異常，請重新貼上 GitHub Fine-grained PAT (github_pat_...)",
        })
      );
      return;
    }

    const targets = resolveDispatchTargets(controller.scheduledTime);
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
          scheduledTime: new Date(controller.scheduledTime).toISOString(),
          results,
        })
      );
    })();

    ctx.waitUntil(runPromise);
  },
};

export default worker;
