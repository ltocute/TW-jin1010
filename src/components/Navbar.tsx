"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { CalendarDays, Database, Radio, Zap } from "lucide-react";

interface NavbarProps {
  isConfigured: boolean;
}

export function Navbar({ isConfigured }: NavbarProps) {
  const pathname = usePathname();

  const navItems = [
    {
      href: "/",
      label: "7×24 即時快訊",
      icon: Zap,
      active: pathname === "/",
    },
    {
      href: "/calendar",
      label: "台美財經日曆",
      icon: CalendarDays,
      active: pathname?.startsWith("/calendar"),
    },
  ];

  return (
    <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-7xl items-center justify-between gap-3 px-3 sm:px-6">
        {/* Brand */}
        <Link href="/" className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#0F172A] text-white shadow-xs">
            <Radio className="h-4 w-4 text-[#DC2626]" />
          </div>
          <div className="flex flex-col">
            <div className="flex items-center gap-1.5">
              <span className="text-base font-extrabold tracking-tight text-[#0F172A]">
                台股戰情
              </span>
              <span className="rounded bg-red-50 px-1.5 py-0.5 font-mono text-[10px] font-bold text-[#DC2626] ring-1 ring-red-200">
                TW-Jin10
              </span>
            </div>
            <span className="hidden text-[11px] text-slate-500 sm:inline">
              台美高度連動極速快訊・總經日曆終端
            </span>
          </div>
        </Link>

        {/* Navigation Links */}
        <nav aria-label="主選單" className="flex items-center gap-1 sm:gap-2">
          {navItems.map((item) => {
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition sm:text-sm ${
                  item.active
                    ? "bg-[#0F172A] text-white shadow-xs"
                    : "text-slate-600 hover:bg-slate-100 hover:text-[#0F172A]"
                }`}
              >
                <Icon className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>

        {/* Live / Data Source Badge */}
        <div className="hidden items-center gap-2 md:flex">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-600">
            <span className="relative flex h-2 w-2">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#DC2626] opacity-75" />
              <span className="relative inline-flex h-2 w-2 rounded-full bg-[#DC2626]" />
            </span>
            <span>UTC+8 台灣時間</span>
          </span>
          <span
            title={
              isConfigured
                ? "已設定 Supabase 環境變數，由 PostgreSQL 透過 ISR 即時讀取"
                : "尚未設定 Supabase 環境變數，目前處於安全降級模式"
            }
            className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium ring-1 ${
              isConfigured
                ? "bg-emerald-50 text-emerald-700 ring-emerald-200"
                : "bg-amber-50 text-amber-800 ring-amber-200"
            }`}
          >
            <Database className="h-3 w-3" />
            {isConfigured ? "Supabase 連線中" : "待設定 Supabase"}
          </span>
        </div>
      </div>
    </header>
  );
}
