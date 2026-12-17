import type { Metadata } from "next";
import { LegalPageLayout } from "@/components/LegalPageLayout";
import { COMPLIANCE_DISCLAIMER } from "@/data/mock-data";
import { SITE_NAME } from "@/lib/site";

const TITLE = "免責聲明｜客觀財經資訊整理，不構成投資建議";
const DESCRIPTION = `${SITE_NAME} 免責聲明：本站資訊與 AI 台股連動分析僅供客觀數據整理與市場參考，不構成任何投資建議或買賣依據。`;

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/disclaimer" },
  openGraph: { type: "website", locale: "zh_TW", url: "/disclaimer", title: TITLE, description: DESCRIPTION },
  twitter: { card: "summary", title: TITLE, description: DESCRIPTION },
};

export default function DisclaimerPage() {
  return (
    <LegalPageLayout title="免責聲明" updatedAt="2026-12-17">
      <p className="rounded-lg border border-red-200 bg-red-50/50 p-4 font-semibold text-[#0F172A]">
        {COMPLIANCE_DISCLAIMER}
      </p>
      <section>
        <h2>一、非投資顧問服務</h2>
        <p>本站並非依《證券投資信託及顧問法》核准之證券投資顧問事業，不提供任何個別有價證券之買賣建議、價位預測或投資組合規劃，亦不從事代客操作或收費推介。</p>
      </section>
      <section>
        <h2>二、內容性質</h2>
        <ul>
          <li>本站內容僅為公開資訊之客觀整理，描述範圍限於事實數據、歷史連動關係、市場資金關注焦點與數據高於／低於預期之比較。</li>
          <li>「台股連動解讀」與「對台股影響」標示（偏多／偏空／中性、利多／利空）僅為依歷史經驗之客觀分類，不代表未來走勢，亦非買賣訊號。</li>
          <li>部分內容由 AI 自動改寫，可能存在延遲、錯漏或與原始資料不一致之情形，請以臺灣證券交易所、證券櫃檯買賣中心、公開資訊觀測站及各原始來源公告為準。</li>
        </ul>
      </section>
      <section>
        <h2>三、風險自負</h2>
        <p>投資涉及風險，過去績效不代表未來表現。投資人應審慎評估自身財務狀況與風險承受能力，獨立判斷並自負投資盈虧。本站對任何依據本站資訊所為之投資決策及其結果，不負任何法律責任。</p>
      </section>
      <section>
        <h2>四、著作權與資料來源</h2>
        <p>本站引用之公開資料版權屬原權利人所有；若有侵權疑慮，請與本站聯繫，將儘速處理。</p>
      </section>
    </LegalPageLayout>
  );
}
