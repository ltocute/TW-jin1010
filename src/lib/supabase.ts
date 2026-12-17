import { createClient, type SupabaseClient } from "@supabase/supabase-js";

const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
const supabaseAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

/**
 * 檢查是否已設定合法的 Supabase 公開連線環境變數
 * 若未設定（例如初次 clone 或 CI 建置階段），查詢層將安全降級不拋錯
 */
export const isSupabaseConfigured = Boolean(
  supabaseUrl &&
    supabaseAnonKey &&
    supabaseUrl.startsWith("http") &&
    supabaseAnonKey.length > 10
);

/**
 * 建立 Server Component 專用的唯讀 Supabase Client
 * - 僅使用 NEXT_PUBLIC_SUPABASE_URL 與 NEXT_PUBLIC_SUPABASE_ANON_KEY（遵循 RLS 公開唯讀規則）
 * - 停用瀏覽器 Session 持久化，確保適用於 Next.js App Router SSR / ISR 環境
 * - 若環境變數未設定，回傳 null 以便呼叫端安全降級
 */
export function createServerSupabaseClient(): SupabaseClient | null {
  if (!isSupabaseConfigured || !supabaseUrl || !supabaseAnonKey) {
    return null;
  }

  return createClient(supabaseUrl, supabaseAnonKey, {
    auth: {
      persistSession: false,
      autoRefreshToken: false,
      detectSessionInUrl: false,
    },
  });
}
