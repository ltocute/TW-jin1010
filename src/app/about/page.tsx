import type { Metadata } from "next";
import { LegalPageLayout } from "@/components/LegalPageLayout";
import { COMPLIANCE_DISCLAIMER } from "@/data/mock-data";
import { SITE_NAME } from "@/lib/site";

const TITLE = "關於本站｜網站定位與資料來源說明";
const DESCRIPTION = `${SITE_NAME} 專注台股與美股高度連動之即時財經快訊與台美財經日曆，說明資料來源、更新頻率與 AI 內容整理方式。`;

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/about" },
  openGraph: { type: "website", locale: "zh_TW", url: "/about", title: TITLE, description: DESCRIPTION },
  twitter: { card: "summary", title: TITLE, description: DESCRIPTION },
};

export default function AboutPage() {
  return (
    <LegalPageLayout title="關於本站" updatedAt="2026-12-17">
      <section>
        <h2>網站定位</h2>
        <p>
          {SITE_NAME} 是一個專注「台股與美股高度連動」的財經資訊終端，提供 7×24
          即時快訊、重要訊息標紅、台股連動白話解讀，以及台美財經日曆（前值／預期／公佈值對比）。
        </p>
      </section>
      <section>
        <h2>資料來源</h2>
        <ul>
          <li>連動指標：加權指數、台積電 ADR、費城半導體、輝達、VIX 與美元兌台幣之公開市場報價。</li>
          <li>台股重訊：臺灣證券交易所與證券櫃檯買賣中心 OpenAPI 公開之上市櫃重大訊息。</li>
          <li>國際財經：各大財經媒體公開 RSS 摘要。</li>
          <li>財經日曆：美國重要總經數據公開週曆與上市櫃法人說明會日程。</li>
        </ul>
      </section>
      <section>
        <h2>內容整理方式</h2>
        <p>
          本站透過自動化程式定時蒐集公開資料，並使用 AI（Google Gemini）進行繁體中文改寫與客觀連動說明。所有內容皆經合規規則過濾，不包含任何買賣建議用語；如有錯漏，請以原始資料來源為準。
        </p>
      </section>
      <section>
        <h2>更新頻率</h2>
        <p>連動指標於台美盤中約每 5 分鐘更新，即時快訊約每 10 分鐘更新，財經日曆於美國數據公佈尖峰約每 15 分鐘更新公佈值。</p>
      </section>
      <p className="rounded-lg bg-[#F8FAFC] p-3 text-xs text-slate-600">{COMPLIANCE_DISCLAIMER}</p>
    </LegalPageLayout>
  );
}
