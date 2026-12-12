// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-12-13 02:10 +08",
  commit: "b5dd43d",
  branch: "redesign/v5-moon",
  pytest: { passed: 981, failed: 0, errors: 0, skipped: 1, total: 982 },
  e2e: { passed: 5, failed: 0, skipped: 0, total: 5 },
  vitest: { passed: 41, failed: 0, skipped: 0, total: 41 },
  gateDates: { pytest: "2026-12-12 20:53", vitest: "2026-12-12 20:39", e2e: "2026-12-13 01:53" },
  dirty: true,
  stale: true,
  eval: { round: "eval-20261130-full1", gatesPassed: 20, gatesTotal: 23, compareOk: true, profile: "full", baselineDate: "2026-11-30", kappa: { pipeline: 0.0, judge: 0.0, n: 100, labelSource: "人工" } },
  corpus: { papers: 20, references: 2391, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
