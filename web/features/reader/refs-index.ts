/** 引用索引（R12 自 reader 页逐字迁出，4.7 [n] 双向跳转数据源）：
 *  页内索引（一次遍历建好）与全量索引（跨页反向跳转懒加载缓存）共用同一
 *  分组引用解析口径——[13, 14] 逐号映射，逗号/中文逗号均认。纯函数。 */
import type { Block } from "./docir-types";

/** refsIndex：[n] → 出现的 block id 列表（当前页；反向跳转/「正文 ×N」计数）。 */
export function buildRefsIndex(blocks: Block[]): Map<number, string[]> {
  const m = new Map<number, string[]>();
  for (const b of blocks) {
    for (const match of b.text.matchAll(/\[(\d{1,3}(?:[,，]\s*\d{1,3})*)\]/g)) {
      for (const raw of match[1].split(/[,，]/)) {
        const n = Number(raw.trim());
        if (!Number.isFinite(n)) continue;
        if (!m.has(n)) m.set(n, []);
        if (!m.get(n)!.includes(b.id)) m.get(n)!.push(b.id);
      }
    }
  }
  return m;
}

export interface GlobalRefHit { bid: string; page: number }

/** 全量 docir 块 → [n] → 首个引用块（跨页跳转；同块重复编号只记首个）。 */
export function buildGlobalRefsIndex(blocks: { id: string; page: number; text?: string }[] | undefined):
  Map<number, GlobalRefHit> {
  const m = new Map<number, GlobalRefHit>();
  for (const b of blocks ?? []) {
    const seen = new Set<number>();
    // 分组引用 [13, 14] 逐号映射：旧正则只认单个 [n]，其余编号全部索引不到
    for (const match of (b.text ?? "").matchAll(/\[(\d{1,3}(?:[,，]\s*\d{1,3})*)\]/g)) {
      for (const raw of match[1].split(/[,，]/)) {
        const k = Number(raw.trim());
        if (!Number.isFinite(k) || seen.has(k)) continue;
        seen.add(k);
        if (!m.has(k)) m.set(k, { bid: b.id, page: b.page });
      }
    }
  }
  return m;
}
