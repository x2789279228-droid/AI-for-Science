// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-11-30 12:09 +08",
  commit: "8195a72",
  branch: "feat/time-ecosystem",
  pytest: { passed: 635, failed: 0, errors: 0, skipped: 1, total: 636 },
  e2e: { passed: 25, failed: 0, skipped: 0, total: 25 },
  eval: { round: "temporal_gate", gatesPassed: 18, gatesTotal: 20, compareOk: true },
  corpus: { papers: 20, references: 2391, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
