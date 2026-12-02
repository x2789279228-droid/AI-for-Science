// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-12-02 14:18 +08",
  commit: "c5adc54",
  branch: "feat/time-ecosystem",
  pytest: { passed: 701, failed: 0, errors: 0, skipped: 1, total: 702 },
  e2e: { passed: 25, failed: 0, skipped: 0, total: 25 },
  eval: { round: "eval-20261130-full1", gatesPassed: 20, gatesTotal: 23, compareOk: true, profile: "full", baselineDate: "2026-11-30", kappa: { pipeline: 0.25, judge: 1.0, n: 65, labelSource: "模型预标（无人工）" } },
  corpus: { papers: 20, references: 2391, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
