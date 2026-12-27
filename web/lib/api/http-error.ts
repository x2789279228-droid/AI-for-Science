/**
 * 非 2xx 响应 → Error 的统一口径（独立模块，不 import client / data-cache，供缓存层复用）。
 *
 * 原 chat.ts 内实现，R10 升为包内共享：此前各域错误口径分叉——有的裸抛「HTTP 400」，
 * 有的 `(await resp.json()).detail` 不带 catch（网关返回 HTML 错误页时直接 SyntaxError）。
 * FastAPI 的参数校验错误 detail 是 [{loc, msg}] 数组，取 msg 拼接（此前会串成
 * 「[object Object]」）。包内共享，不入桶导出。
 */
export async function httpError(resp: Response): Promise<Error> {
  let detail: unknown = "";
  try {
    detail = (await resp.json())?.detail;   // 读不出 JSON（网关错误页）→ 只报状态码
  } catch { /* 忽略 */ }
  const text = Array.isArray(detail)
    ? detail.map((d) => (d && typeof d === "object" && "msg" in d ? String(d.msg) : String(d))).join("；")
    : String(detail ?? "");
  return new Error(text ? `HTTP ${resp.status}：${text}` : `HTTP ${resp.status}`);
}
