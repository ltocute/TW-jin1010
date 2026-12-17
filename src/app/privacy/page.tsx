import type { Metadata } from "next";
import { LegalPageLayout } from "@/components/LegalPageLayout";
import { SITE_NAME } from "@/lib/site";

const TITLE = "隱私權政策｜Cookie 與廣告個人化說明";
const DESCRIPTION = `${SITE_NAME} 隱私權政策，說明 Cookie 使用、第三方服務與 Google AdSense 個人化廣告相關事項。`;

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/privacy" },
  openGraph: { type: "website", locale: "zh_TW", url: "/privacy", title: TITLE, description: DESCRIPTION },
  twitter: { card: "summary", title: TITLE, description: DESCRIPTION },
};

export default function PrivacyPage() {
  return (
    <LegalPageLayout title="隱私權政策" updatedAt="2026-12-17">
      <section>
        <h2>一、適用範圍</h2>
        <p>本政策適用於您瀏覽 {SITE_NAME}（以下稱「本站」）時所涉及之資料蒐集與使用。本站目前不提供會員註冊，亦不主動蒐集您的姓名、電話等個人識別資料。</p>
      </section>
      <section>
        <h2>二、Cookie 與瀏覽紀錄</h2>
        <p>本站及第三方服務可能使用 Cookie 或類似技術，記錄瀏覽器類型、造訪頁面與時間等非個人識別資訊，用於流量統計、網站效能改善與廣告投放。您可透過瀏覽器設定拒絕或刪除 Cookie，但部分功能可能因此受到影響。</p>
      </section>
      <section>
        <h2>三、Google AdSense 與個人化廣告</h2>
        <ul>
          <li>本站未來可能使用 Google AdSense 等第三方廣告服務。Google 等第三方供應商會使用 Cookie，依據您先前造訪本站或其他網站的紀錄放送廣告。</li>
          <li>Google 使用廣告 Cookie，可讓 Google 及其合作夥伴根據您造訪本站和／或網際網路上其他網站的情形，向您放送適合的廣告。</li>
          <li>
            您可前往{" "}
            <a href="https://adssettings.google.com/" target="_blank" rel="noopener noreferrer" className="font-semibold text-[#0F172A] underline">
              Google 廣告設定
            </a>{" "}
            停用個人化廣告，或造訪{" "}
            <a href="https://www.aboutads.info/" target="_blank" rel="noopener noreferrer" className="font-semibold text-[#0F172A] underline">
              aboutads.info
            </a>{" "}
            停用第三方供應商的個人化廣告 Cookie。
          </li>
        </ul>
      </section>
      <section>
        <h2>四、第三方服務</h2>
        <p>本站使用雲端託管與資料庫服務提供網頁與資料存取，相關服務商可能依其隱私權政策處理技術性存取紀錄（如 IP 位址與請求時間）。</p>
      </section>
      <section>
        <h2>五、政策修訂</h2>
        <p>本站得隨時修訂本政策，修訂後將公告於本頁，並更新「最後更新」日期。</p>
      </section>
    </LegalPageLayout>
  );
}
