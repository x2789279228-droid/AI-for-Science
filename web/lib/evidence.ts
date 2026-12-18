// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-12-13 11:14 +08",
  commit: "c35e5133",
  branch: "redesign/v5-moon",
  pytest: { passed: 1074, failed: 0, errors: 0, skipped: 4, total: 1078 },
  e2e: { passed: 43, failed: 0, skipped: 0, total: 43 },
  vitest: { passed: 202, failed: 0, skipped: 0, total: 202 },
  gateDates: { pytest: "2026-12-13 10:16", vitest: "2026-12-13 11:10", e2e: "2026-12-13 10:56" },
  dirty: false,
  stale: false,
  eval: { round: "full-20261213", gatesPassed: 18, gatesTotal: 20, compareOk: false, profile: "full", baselineDate: "2026-12-13", kappa: { pipeline: 0.0, judge: 0.0, n: 100, labelSource: "人工" } },
  corpus: { papers: 20, references: 2391, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
