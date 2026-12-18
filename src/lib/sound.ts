"use client";

/**
 * 輕量級 Web Audio API 即時新聞提醒音效（零外部音檔依賴、低延遲）
 * - 一般新聞：清脆雙音（A5 -> D6）
 * - 重要標紅新聞（4~5★）：醒目三音（A5 -> D6 -> E6）
 */

let sharedAudioCtx: AudioContext | null = null;

function getAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  const AudioCtx =
    window.AudioContext ||
    (window as unknown as { webkitAudioContext?: typeof AudioContext })
      .webkitAudioContext;
  if (!AudioCtx) return null;

  if (!sharedAudioCtx) {
    sharedAudioCtx = new AudioCtx();
  }
  return sharedAudioCtx;
}

/**
 * 因應瀏覽器自動播放政策，於使用者首次點擊或按鍵時喚醒 AudioContext
 */
export function unlockAudioContext(): void {
  const ctx = getAudioContext();
  if (ctx && ctx.state === "suspended") {
    ctx.resume().catch(() => {
      // 瀏覽器尚未允許播放時靜默略過
    });
  }
}

/**
 * 播放即時新聞更新提醒聲
 * @param isImportant 是否包含 4~5 星重要標紅快訊
 */
export function playNewsAlertSound(isImportant = false): void {
  const ctx = getAudioContext();
  if (!ctx) return;

  const playNotes = () => {
    try {
      const now = ctx.currentTime;
      const notes = isImportant
        ? [
            { freq: 880, start: 0, dur: 0.11, gain: 0.12 },
            { freq: 1174.66, start: 0.1, dur: 0.12, gain: 0.13 },
            { freq: 1318.51, start: 0.21, dur: 0.18, gain: 0.14 },
          ]
        : [
            { freq: 880, start: 0, dur: 0.1, gain: 0.1 },
            { freq: 1174.66, start: 0.09, dur: 0.15, gain: 0.11 },
          ];

      for (const note of notes) {
        const osc = ctx.createOscillator();
        const gainNode = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(note.freq, now + note.start);

        gainNode.gain.setValueAtTime(0.0001, now + note.start);
        gainNode.gain.exponentialRampToValueAtTime(
          note.gain,
          now + note.start + 0.015
        );
        gainNode.gain.exponentialRampToValueAtTime(
          0.0001,
          now + note.start + note.dur
        );

        osc.connect(gainNode);
        gainNode.connect(ctx.destination);
        osc.start(now + note.start);
        osc.stop(now + note.start + note.dur + 0.02);
      }
    } catch {
      // 靜默處理音訊裝置異常，不影響主介面
    }
  };

  if (ctx.state === "suspended") {
    ctx
      .resume()
      .then(playNotes)
      .catch(() => {
        // 使用者尚未互動前瀏覽器可能封鎖音效
      });
  } else {
    playNotes();
  }
}
