import { redirect } from "next/navigation";

/**
 * v3：/ideas 与图谱页「研究缝隙分析」是同一后端能力（POST /api/ideas）的两套 UI，
 * 收敛为图谱页一处（id="ideas" 锚点卡）。本路由保留地址兼容 → 308 重定向。
 */
export default function IdeasRedirectPage() {
  redirect("/graph#ideas");
}
