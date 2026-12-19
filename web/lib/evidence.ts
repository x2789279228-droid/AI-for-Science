// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-12-19 17:02 +08",
  commit: "6afce2ed",
  branch: "feat/tiered-indexing",
  pytest: { passed: 1090, failed: 0, errors: 0, skipped: 4, total: 1094 },
  e2e: { passed: 43, failed: 0, skipped: 0, total: 43 },
  vitest: { passed: 202, failed: 0, skipped: 0, total: 202 },
  gateDates: { pytest: "2026-12-18 23:10", vitest: "2026-12-13 11:10", e2e: "2026-12-19 17:02" },
  dirty: true,
  stale: false,
  eval: { round: "eval-full-after", gatesPassed: 18, gatesTotal: 20, compareOk: false, profile: "full", baselineDate: "2026-12-13", kappa: { pipeline: 0.0, judge: 0.0, n: 100, labelSource: "人工" } },
  corpus: { papers: 24, references: 2501, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
