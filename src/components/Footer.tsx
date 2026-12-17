import Link from "next/link";
import { ShieldAlert } from "lucide-react";
import { COMPLIANCE_DISCLAIMER } from "@/data/mock-data";

export function Footer() {
  return (
    <footer className="mt-12 border-t border-slate-200 bg-[#F8FAFC] pb-24 md:pb-10">
      <div className="mx-auto max-w-7xl px-4 py-8 sm:px-6">
        {/* 台灣證券投資信託及顧問法 合規免責聲明 */}
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
          <div className="flex items-start gap-2.5">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
            <div className="space-y-1 text-xs leading-relaxed text-slate-600">
              <p className="font-semibold text-[#0F172A]">
                法定免責聲明（台灣法規合規護欄）
              </p>
              <p>{COMPLIANCE_DISCLAIMER}</p>
            </div>
          </div>
        </div>

        <div className="mt-6 flex flex-col items-center justify-between gap-3 text-xs text-slate-500 sm:flex-row">
          <p>
            © {new Date().getFullYear()} 台股戰情 TW-Jin10 ·
            專注台股與美股高度連動的極速財經資訊終端
          </p>
          <nav
            aria-label="頁尾連結"
            className="flex flex-wrap items-center justify-center gap-x-4 gap-y-2"
          >
            <Link href="/" className="hover:text-[#0F172A]">
              即時市場快訊
            </Link>
            <Link href="/calendar" className="hover:text-[#0F172A]">
              台美財經日曆
            </Link>
            <Link href="/about" className="hover:text-[#0F172A]">
              關於本站
            </Link>
            <Link href="/privacy" className="hover:text-[#0F172A]">
              隱私權政策
            </Link>
            <Link href="/disclaimer" className="hover:text-[#0F172A]">
              免責聲明
            </Link>
          </nav>
        </div>
      </div>
    </footer>
  );
}
