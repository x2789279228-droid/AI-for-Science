import { redirect } from "next/navigation";

/**
 * v3：/chat → /（对话优先首页）。保留全部查询参数（?paper=、?theme= 等），
 * 深链与既有入口（侧栏文献树 /chat?paper=、阅读器「去提问」）零改动兼容。
 */
export default function ChatRedirectPage({
  searchParams,
}: {
  searchParams?: Record<string, string | string[] | undefined>;
}) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(searchParams ?? {})) {
    if (typeof v === "string") qs.set(k, v);
    else if (Array.isArray(v) && v.length > 0) qs.set(k, v[0]);
  }
  const q = qs.toString();
  redirect(q ? `/?${q}` : "/");
}
