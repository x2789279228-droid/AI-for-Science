// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-12-23 20:06 +08",
  commit: "912884cc",
  branch: "test/supplement-202612",
  pytest: { passed: 1122, failed: 0, errors: 0, skipped: 4, total: 1126 },
  e2e: { passed: 49, failed: 0, skipped: 0, total: 49 },
  vitest: { passed: 202, failed: 0, skipped: 0, total: 202 },
  gateDates: { pytest: "2026-12-19 22:18", vitest: "2026-12-19 22:03", e2e: "2026-12-19 22:03" },
  dirty: true,
  stale: true,
  eval: { round: "perf-20261223_full", gatesPassed: 19, gatesTotal: 20, compareOk: true, profile: "full", baselineDate: "2026-12-13", kappa: { pipeline: 0.0, judge: 0.0, n: 100, labelSource: "人工" } },
  corpus: { papers: 20, references: 2391, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
