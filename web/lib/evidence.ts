// 自动生成：scripts/write_evidence.py —— 请勿手改。
// README / /judge / /health 的数字唯一来源；更新方式见文件头说明。
export const EVIDENCE = {
  generatedAt: "2026-11-29 19:06 +08",
  commit: "4b19d87",
  branch: "feat/time-ecosystem",
  pytest: { passed: 572, failed: 0, errors: 0, skipped: 1, total: 573 },
  e2e: { passed: 24, failed: 0, skipped: 0, total: 24 },
  eval: { round: "time-final2", gatesPassed: 18, gatesTotal: 20, compareOk: true },
  corpus: { papers: 20, references: 2391, source: "scholar.db" },
} as const;

export type Evidence = typeof EVIDENCE;
