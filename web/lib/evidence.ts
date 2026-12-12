// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-12-13 03:07 +08",
  commit: "021bc3af",
  branch: "redesign/v5-moon",
  pytest: { passed: 1072, failed: 0, errors: 0, skipped: 4, total: 1076 },
  e2e: { passed: 43, failed: 0, skipped: 0, total: 43 },
  vitest: { passed: 46, failed: 0, skipped: 0, total: 46 },
  gateDates: { pytest: "2026-12-13 03:05", vitest: "2026-12-13 02:43", e2e: "2026-12-13 02:54" },
  dirty: true,
  stale: false,
  eval: { round: "full-20261213", gatesPassed: 18, gatesTotal: 20, compareOk: false, profile: "full", baselineDate: "2026-12-13", kappa: { pipeline: 0.0, judge: 0.0, n: 100, labelSource: "人工" } },
  corpus: { papers: 20, references: 2391, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
