import { redirect } from "next/navigation";

/**
 * v3：/ideas 与图谱页「研究缝隙分析」是同一后端能力（POST /api/ideas）的两套 UI，
 * 收敛为图谱页一处（id="ideas" 锚点卡）。本路由保留地址兼容 → 307 重定向。
 *
 * 必须动态渲染：静态预渲染的 redirect() 页在生产 `next start` 下对直接 GET 只回
 * 307 而不带 Location 头（重定向指令仅藏在 RSC payload 里），浏览器地址栏直达会
 * 落到空白错误壳——「研究缝隙打不开」的根因。force-dynamic 让 redirect() 在请求
 * 时执行，307 必带 Location，与 dev 行为一致。
 */
export const dynamic = "force-dynamic";

export default function IdeasRedirectPage() {
  redirect("/graph#ideas");
}

