// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-12-27 09:28 +08",
  commit: "534dfaf7",
  branch: "main",
  pytest: { passed: 2670, failed: 0, errors: 0, skipped: 4, total: 2674 },
  e2e: { passed: 70, failed: 0, skipped: 3, total: 73 },
  vitest: { passed: 1181, failed: 0, skipped: 0, total: 1181 },
  gateDates: { pytest: "2026-12-27 09:12", vitest: "2026-12-27 08:49", e2e: "2026-12-27 08:59" },
  dirty: true,
  stale: false,
  eval: { round: "full-auto", gatesPassed: 23, gatesTotal: 23, compareOk: true, profile: "full", baselineDate: "2026-12-13", kappa: { pipeline: 0.5, judge: 0.69, n: 90, labelSource: "人工（60/90，其余模型预标）" } },
  corpus: { papers: 20, references: 2391, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
