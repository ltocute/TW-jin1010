import Link from "next/link";
import type { ReactNode } from "react";

interface LegalPageLayoutProps {
  title: string;
  updatedAt: string;
  children: ReactNode;
}

/** 法規與說明頁共用版型（Server Component） */
export function LegalPageLayout({ title, updatedAt, children }: LegalPageLayoutProps) {
  return (
    <div className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
      <nav aria-label="麵包屑導覽" className="mb-4 text-xs text-slate-500">
        <Link href="/" className="hover:text-[#0F172A]">
          首頁
        </Link>
        <span className="mx-1.5">/</span>
        <span className="text-slate-700">{title}</span>
      </nav>
      <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs sm:p-8">
        <h1 className="text-xl font-extrabold text-[#0F172A] sm:text-2xl">{title}</h1>
        <p className="mt-1 text-xs text-slate-500">最後更新：{updatedAt}</p>
        <div className="mt-6 space-y-6 text-sm leading-7 text-slate-700 [&_h2]:text-base [&_h2]:font-bold [&_h2]:text-[#0F172A] [&_li]:ml-5 [&_li]:list-disc">
          {children}
        </div>
      </article>
    </div>
  );
}
