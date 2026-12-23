// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-12-24 00:21 +08",
  commit: "316946aa",
  branch: "perf/round1-20261223",
  pytest: { passed: 1354, failed: 0, errors: 0, skipped: 4, total: 1358 },
  e2e: { passed: 51, failed: 0, skipped: 0, total: 51 },
  vitest: { passed: 234, failed: 0, skipped: 0, total: 234 },
  gateDates: { pytest: "2026-12-23 21:41", vitest: "2026-12-23 21:13", e2e: "2026-12-24 00:19" },
  dirty: false,
  stale: false,
  eval: { round: "perf-20261223_full", gatesPassed: 20, gatesTotal: 20, compareOk: true, profile: "full", baselineDate: "2026-12-13", kappa: { pipeline: 0.0, judge: 0.0, n: 100, labelSource: "人工" } },
  corpus: { papers: 20, references: 2391, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
