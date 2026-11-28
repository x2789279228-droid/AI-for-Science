"use client";

/**
 * 3D 星图惰性加载器（子午星图 P1）：与 lib/g6-loader.ts 同一模式——
 * three + 3d-force-graph 合计约 1.2MB，不进首包；首次需要时动态 import，
 * 全应用共享同一份模块 Promise（并发调用不重复下载）。
 * 类型引用用 `import type`（编译期擦除，零运行时成本）。
 */
let _mod: Promise<typeof import("3d-force-graph")> | null = null;

export function loadStarMap(): Promise<typeof import("3d-force-graph")> {
  _mod ??= import("3d-force-graph");
  return _mod;
}
