/**
 * lib/api 桶导出面等价测试（R10）。
 *
 * 背景：api.ts(1685 行) 拆为 lib/api/ 域包后，`@/lib/api` 经目录解析到桶
 * index.ts。本测试把「拆包前 api.ts 的全部 141 个公开导出名」钉成基线，
 * 逐名核对桶导出——多导出（内部实现泄漏）与少导出（消费方断裂）都算回归。
 * 基线扩展在此登记：2026-12-22 实体图域 +2 个值（fetchKg / fetchKgEntity）与 14 个类型（Kg*）；
 * 2026-12-25 O1 V6 写作页 +3 个值（planWriting / streamWritingDraft / getWritingDraft）与 5 个类型
 * （WritingPlanOut / WritingPlanSection / WritingDraftOut / WritingDraftSection / WritingCoverage）；
 * 2026-12-25 论断图域 +3 个值（fetchClaims / fetchClaim / fetchClaimConflicts）与 10 个类型（Claim*）。
 *
 * 运行：cd web && pnpm test:unit
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { test } from "vitest";

import * as api from "@/lib/api";

/** 原 api.ts 全部公开导出（git show refactor 起点 lib/api.ts 的 export 清单，
 *  按域分组；含两个同名 GraphNode 的声明合并超集）。 */
const EXPECTED_VALUES = [
  // client
  "API", "uuid", "copyText", "invalidateApiCache", "userId",
  // papers
  "fetchHealth", "listPapers", "fetchFamilies", "getPaper",
  "fetchDocirOutline", "fetchDocirPage",
  "uploadPaperWithProgress", "batchUploadPapers", "deletePaper", "renamePaper",
  "restorePaper", "reparsePaper", "cancelJob", "dedupDecision", "searchPaper",
  // diff
  "startVersionDiff", "fetchVersionDiff",
  // chat
  "streamChat", "resumeChat", "stopChat", "convKeyFor", "listConversations",
  "getConversationTurns", "renameConversation", "deleteConversation", "fetchQaTraceOrNull",
  // trace
  "fetchHealthReport", "fetchQaRecent", "fetchQaTrace",
  // translate
  "streamTranslate", "fetchTranslation", "translateSelection",
  "fetchTerminology", "addTerm",
  // discover
  "streamDiscover", "discoverDownload", "multiDownload", "fetchRepro",
  "streamMultiSearch", "trackingApi", "recommendApi",
  // graph
  "fetchGraph", "fetchGraphSky",
  // kg（实体图 / GraphRAG，四通道检索——2026-12-22 基线扩展：只读两个端点）
  "fetchKg", "fetchKgEntity",
  // claims（论断图 / V2 论断图谱——2026-12-25 基线扩展：清单 / 详情 / 冲突面，只读三个端点）
  "fetchClaims", "fetchClaim", "fetchClaimConflicts",
  // insights
  "streamSurvey", "streamFutureChecks", "streamCommunitySummary", "streamIdeas",
  // copilot（2026-12-25 O1 +3：V6 写作页 plan / draft / resume）
  "streamWriting", "datasetApi", "buildChart", "generateDiagram", "zh2enTranslate",
  "planWriting", "streamWritingDraft", "getWritingDraft",
  // memory
  "fetchMemoryTimeline", "fetchMemoryHypotheses", "postMemoryBrief",
];

const EXPECTED_TYPES = [
  // types（chat 协议）
  "Hit", "Support", "Claim", "Anchor", "TraceCard", "FinalEvent", "TimeWindowInfo",
  "MemoryAnchor", "MemoryBriefEvent", "BriefItem", "BriefEvidence", "GraphNode",
  "GraphData", "Outline", "ChartSpec", "Handoff", "CompareCell", "CompareRow",
  "CompareTable", "ArtifactEvent", "PlanStep", "PlanEvent", "ToolCallEvent",
  "ToolResultEvent", "EvidenceEvent", "VerifierEvent", "TLEvent", "QaTrace", "SSEHandlers",
  // papers
  "DedupAlert", "DocType", "Paper", "PaperMeta", "Job", "Health",
  "FamilyVersion", "FamilyGroup", "UploadResult", "BatchItemResult",
  "DedupDecision", "DecisionResult", "SearchHit",
  // diff
  "DiffPara", "DiffSection", "DiffPayload",
  // chat
  "ConversationInfo", "TurnRecord",
  // trace
  "HealthScore", "HealthReport", "QaRecentItem",
  // translate（V7/V9 方针：证据卡与句级对齐载荷类型 +2）
  "TranslationEntry", "TermHit", "SelectionResult", "TermEntry", "RefEntry", "TranslateHandlers",
  "AlignPair", "TranslationAlignment",
  // discover
  "ArxivEntry", "ReproRepo", "DiscoverHandlers", "MultiEntry",
  "TrackingSub", "TrackedItem", "Recommendation",
  // graph
  "GraphEdgeW", "GraphCommunity", "GraphInsights", "FullGraph", "SkyRef", "GraphSky",
  // kg（实体图）
  "KgAnchor", "KgCommunity", "KgEdge", "KgEdgeEvidence", "KgEntityChunk", "KgEntityDetail",
  "KgEntityPaper", "KgEntitySource", "KgEntityType", "KgNeighbor", "KgNode", "KgPayload",
  "KgStats", "KgSummaryStatus",
  // claims（论断图，2026-12-25 基线扩展）
  "ClaimConflict", "ClaimDetail", "ClaimEdgeIn", "ClaimEdgeOut", "ClaimEvidence",
  "ClaimEvidenceStatus", "ClaimItem", "ClaimPolarity", "ClaimRelation", "ClaimRelationSource",
  // insights
  "SurveySection", "SurveyOut", "FutureCheckItem", "SummaryHandlers", "IdeaItem", "IdeasHandlers",
  // copilot（2026-12-25 O1 +5：V6 写作页类型）
  "WritingSection", "WritingOut", "DatasetMeta", "ChartOut", "DiagramOut",
  "WritingPlanOut", "WritingPlanSection", "WritingDraftOut", "WritingDraftSection", "WritingCoverage",
  // memory
  "MemoryEvent", "MemoryEdge", "TimelineResp", "HypothesisItem",
];

test("桶导出面 == 原 api.ts 公开导出面（值，逐名）", () => {
  const actual = Object.keys(api);
  for (const name of EXPECTED_VALUES) {
    assert.ok(name in api, `缺失值导出：${name}`);
  }
  const extra = actual.filter((n) => !EXPECTED_VALUES.includes(n));
  assert.deepEqual(extra, [], `桶多导出（内部实现泄漏）：${extra.join(", ")}`);
  assert.equal(actual.length, EXPECTED_VALUES.length);
});

test("类型导出可经运行时命名空间探针核对（编译期由 tsc 保证，此处防桶漏接）", () => {
  // 类型在运行时无实体；核对方式：桶文件源码含每个类型名的 export type 行。
  // （真正的类型等价由 tsc --noEmit 全量门禁保证——本测试只防「漏 export 行」。）
  const src = readFileSync(path.resolve(process.cwd(), "lib/api/index.ts"), "utf8");
  const missing = EXPECTED_TYPES.filter((t) => !new RegExp(`\\b${t},?\\b`).test(src));
  assert.deepEqual(missing, [], `桶 index.ts 缺类型导出行：${missing.join(", ")}`);
});

test("包内私有实现不入桶（consumeSSE/_consumeSse/_uidHeaders）", () => {
  for (const priv of ["consumeSSE", "_consumeSse", "_uidHeaders"]) {
    assert.ok(!(priv in api), `私有实现泄漏到桶导出：${priv}`);
  }
});

test("API 基址与 uuid/userId/convKeyFor 行为口径不变", () => {
  assert.equal(api.API, "http://localhost:8100");
  const u = api.uuid();
  assert.match(u, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  assert.equal(api.userId(), api.userId(), "userId 同页稳定");
  assert.equal(api.convKeyFor("paper"), "meridian_conversation_id:paper");
  assert.equal(api.convKeyFor("general"), "meridian_conversation_id:general");
});
