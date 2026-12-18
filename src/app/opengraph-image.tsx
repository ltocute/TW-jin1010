import { ImageResponse } from "next/og";

export const alt = "台股戰情 TW-Jin10｜台美政治財金即時新聞匯集・台股產業鏈連動終端";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function OpenGraphImage() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          background: "linear-gradient(135deg, #0F172A 0%, #1E293B 60%, #0F172A 100%)",
          padding: "56px 64px",
          color: "#FFFFFF",
          fontFamily: "sans-serif",
        }}
      >
        {/* Top brand bar */}
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "16px" }}>
            <div
              style={{
                width: "16px",
                height: "48px",
                borderRadius: "6px",
                backgroundColor: "#DC2626",
              }}
            />
            <div style={{ display: "flex", flexDirection: "column" }}>
              <span style={{ fontSize: "28px", fontWeight: 800, letterSpacing: "0.04em" }}>
                TW-JIN10
              </span>
              <span style={{ fontSize: "16px", color: "#94A3B8" }}>
                TAIWAN-US MARKET TERMINAL
              </span>
            </div>
          </div>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "10px",
              padding: "10px 20px",
              borderRadius: "999px",
              backgroundColor: "rgba(220, 38, 38, 0.2)",
              border: "1px solid rgba(220, 38, 38, 0.5)",
              color: "#FCA5A5",
              fontSize: "20px",
              fontWeight: 700,
            }}
          >
            7×24 LIVE
          </div>
        </div>

        {/* Center headline */}
        <div style={{ display: "flex", flexDirection: "column", gap: "18px" }}>
          <div style={{ fontSize: "58px", fontWeight: 900, lineHeight: 1.15 }}>
            台股戰情 TW-Jin10
          </div>
          <div style={{ fontSize: "28px", color: "#CBD5E1", lineHeight: 1.4 }}>
            台美政治財金即時新聞匯集・台股產業鏈連動終端
          </div>
        </div>

        {/* Bottom feature pills */}
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ display: "flex", gap: "14px" }}>
            {["2330 / NVDA / SOX 連動", "台美日財經日曆", "6H 綜合報告"].map(
              (label) => (
                <div
                  key={label}
                  style={{
                    padding: "10px 18px",
                    borderRadius: "10px",
                    backgroundColor: "rgba(255,255,255,0.08)",
                    border: "1px solid rgba(255,255,255,0.15)",
                    fontSize: "20px",
                    color: "#E2E8F0",
                  }}
                >
                  {label}
                </div>
              )
            )}
          </div>
          <div style={{ fontSize: "18px", color: "#94A3B8" }}>UTC+8 台灣時間</div>
        </div>
      </div>
    ),
    { ...size }
  );
}
