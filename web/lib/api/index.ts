/** API 桶导出（R10）：lib/api.ts(1685 行) → lib/api/ 域包。
 *
 * 导入面与原 api.ts 完全一致（`@/lib/api` 经目录解析到本桶），消费方零改动；
 * 值导出与类型导出分列（isolatedModules）。包内私有（不入桶）：sse.consumeSSE、
 * sse._consumeSse、client._uidHeaders。
 *
 * 域划分：client 基础设施 / sse 帧解析 / types 协议类型（叶子）/
 * papers 论文与检索 / diff DiffLens / chat 问答与会话 / trace 回放与健康报告 /
 * translate 翻译 / discover 发现与追踪 / graph 图谱 / kg 实体图（GraphRAG）/
 * insights 洞察 / copilot 写作可视化 / memory 记忆。 */

// ---- client：基址与浏览器基础设施 ----
export {
  API,
  uuid,
  copyText,
  invalidateApiCache,
  userId,
} from "./client";

// ---- types：chat SSE 协议与跨域共享类型（叶子） ----
export type {
  Anchor,
  ArtifactEvent,
  BriefEvidence,
  BriefItem,
  ChartSpec,
  Claim,
  CompareCell,
  CompareRow,
  CompareTable,
  EvidenceEvent,
  FinalEvent,
  GraphData,
  GraphNode,
  Handoff,
  Hit,
  MemoryAnchor,
  MemoryBriefEvent,
  Outline,
  PlanEvent,
  PlanStep,
  QaTrace,
  SSEHandlers,
  Support,
  TLEvent,
  TimeWindowInfo,
  ToolCallEvent,
  ToolResultEvent,
  TraceCard,
  VerifierEvent,
} from "./types";

// ---- papers：论文列表/详情/族/CRUD/上传/去重决策/全文搜索 ----
export {
  batchUploadPapers,
  cancelJob,
  dedupDecision,
  deletePaper,
  fetchDocirOutline,
  fetchDocirPage,
  fetchFamilies,
  fetchHealth,
  getPaper,
  listPapers,
  reparsePaper,
  restorePaper,
  searchPaper,
  renamePaper,
  uploadPaperWithProgress,
} from "./papers";
export type {
  BatchItemResult,
  DecisionResult,
  DedupAlert,
  DedupDecision,
  DocType,
  FamilyGroup,
  FamilyVersion,
  Health,
  Job,
  Paper,
  PaperMeta,
  SearchHit,
  UploadResult,
} from "./papers";

// ---- diff：DiffLens 版本差异 ----
export { fetchVersionDiff, startVersionDiff } from "./diff";
export type { DiffPara, DiffPayload, DiffSection } from "./diff";

// ---- chat：流式问答与会话 ----
export {
  convKeyFor,
  deleteConversation,
  fetchQaTraceOrNull,
  getConversationTurns,
  listConversations,
  renameConversation,
  resumeChat,
  stopChat,
  streamChat,
} from "./chat";
export type { ConversationInfo, TurnRecord } from "./chat";

// ---- trace：回放与健康报告 ----
export { fetchHealthReport, fetchQaRecent, fetchQaTrace } from "./trace";
export type { HealthReport, HealthScore, QaRecentItem } from "./trace";

// ---- translate：块级翻译/划词/术语表 ----
export {
  addTerm,
  fetchTerminology,
  fetchTranslation,
  streamTranslate,
  translateSelection,
} from "./translate";
export type {
  AlignPair,
  FidelityWarning,
  RefEntry,
  SelectionResult,
  TermEntry,
  TermHit,
  TranslateHandlers,
  TranslationAlignment,
  TranslationEntry,
} from "./translate";

// ---- discover：发现/多源检索/追踪/推荐 ----
export {
  discoverDownload,
  fetchRepro,
  multiDownload,
  recommendApi,
  streamDiscover,
  streamMultiSearch,
  trackingApi,
} from "./discover";
export type {
  ArxivEntry,
  DiscoverHandlers,
  MultiEntry,
  Recommendation,
  ReproRepo,
  TrackedItem,
  TrackingSub,
} from "./discover";

// ---- graph：全图与星野 ----
export { fetchGraph, fetchGraphSky } from "./graph";
export type {
  BurstItem,
  EvoEvent,
  EvoSnapshot,
  EvoThread,
  EvoTrend,
  FullGraph,
  GraphBursts,
  GraphCommunity,
  GraphDynamics,
  GraphEdgeW,
  GraphEvolution,
  GraphInsights,
  GraphLineage,
  GraphSky,
  LineagePath,
  SkyRef,
} from "./graph";

// ---- kg：实体图（GraphRAG，四通道检索）——载荷与实体详情，只读 ----
export { fetchKg, fetchKgEntity } from "./kg";
export type {
  KgAnchor,
  KgCommunity,
  KgEdge,
  KgEdgeEvidence,
  KgEntityChunk,
  KgEntityDetail,
  KgEntityPaper,
  KgEntitySource,
  KgEntityType,
  KgNeighbor,
  KgNode,
  KgPayload,
  KgStats,
  KgSummaryStatus,
} from "./kg";

// ---- claims：论断图（V2 论断图谱）——清单/节点详情/冲突面，只读 ----
export { fetchClaim, fetchClaimConflicts, fetchClaims } from "./claims";
export type {
  ClaimConflict,
  ClaimDetail,
  ClaimEdgeIn,
  ClaimEdgeOut,
  ClaimEvidence,
  ClaimEvidenceStatus,
  ClaimItem,
  ClaimPolarity,
  ClaimRelation,
  ClaimRelationSource,
} from "./claims";

// ---- insights：综述/进展核查/社区综述/FutureWork ----
export {
  streamCommunitySummary,
  streamFutureChecks,
  streamIdeas,
  streamSurvey,
} from "./insights";
export type {
  FutureCheckItem,
  IdeaItem,
  IdeasHandlers,
  SummaryHandlers,
  SurveyOut,
  SurveySection,
} from "./insights";

// ---- copilot：写作/数据集/图表/拓扑图 ----
export {
  buildChart,
  datasetApi,
  generateDiagram,
  getWritingDraft,
  planWriting,
  streamWriting,
  streamWritingDraft,
  zh2enTranslate,
} from "./copilot";
export type {
  ChartOut,
  DatasetMeta,
  DiagramOut,
  WritingCoverage,
  WritingDraftOut,
  WritingDraftSection,
  WritingOut,
  WritingPlanOut,
  WritingPlanSection,
  WritingSection,
} from "./copilot";

// ---- memory：时间线/假设/按需简报 ----
export { fetchMemoryHypotheses, fetchMemoryTimeline, postMemoryBrief } from "./memory";
export type { HypothesisItem, MemoryEdge, MemoryEvent, TimelineResp } from "./memory";
