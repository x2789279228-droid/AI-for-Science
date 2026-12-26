// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-12-26 16:05 +08",
  commit: "d57f1653",
  branch: "main",
  pytest: { passed: 1769, failed: 0, errors: 0, skipped: 4, total: 1773 },
  e2e: { passed: 62, failed: 0, skipped: 1, total: 63 },
  vitest: { passed: 269, failed: 0, skipped: 0, total: 269 },
  gateDates: { pytest: "2026-12-26 16:01", vitest: "2026-12-26 13:21", e2e: "2026-12-26 13:20" },
  dirty: false,
  stale: false,
  eval: { round: "full-auto", gatesPassed: 23, gatesTotal: 23, compareOk: true, profile: "full", baselineDate: "2026-12-13", kappa: { pipeline: 0.45, judge: null, n: 90, labelSource: "模型预标（无人工）" } },
  corpus: { papers: 20, references: 2391, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
