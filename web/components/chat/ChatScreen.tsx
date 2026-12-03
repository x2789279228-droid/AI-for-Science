"use client";

/**
 * 对话页（ChatScreen）：溯源问答的流式机器 + 消息流编排。
 * v4 结构：
 *   - 流式/SSE/断点恢复/会话协调逻辑全部在本文件（逻辑与 v3 一致）
 *   - 输入框 → chat/Composer；回答附属部件 → chat/AnswerParts；共享常量 → chat/chat-shared
 *   - 外观由 app/styles/chat.css + markdown.css 承载（chatglm.cn 同款规格）
 */
import { useEffect, useMemo, useRef, useState } from "react";
import "katex/dist/katex.min.css";
import {
  Anchor, ChartSpec, ConversationInfo, FinalEvent, Hit, MemoryAnchor, MemoryBriefEvent, Paper,
  TLEvent, TraceCard, TurnRecord,
  convKeyFor, copyText, uuid,
  fetchQaTraceOrNull, getConversationTurns, getPaper, listConversations, listPapers,
  postMemoryBrief, resumeChat, stopChat, streamChat,
} from "@/lib/api";
import {
  Activity, AlertCircle, ArrowDown, Chat, Copy, LogoMark, Refresh, X,
} from "@/components/icons";
import { useShell } from "@/components/ShellContext";
import { useIsland } from "@/lib/island";
import TracePanel from "@/components/chat/TracePanel";
import ChartCard from "@/components/chat/ChartCard";
import ThinkingBlock from "@/components/chat/ThinkingBlock";
import MarkdownWithCitations from "@/components/chat/MarkdownWithCitations";
import EvidenceTimeBand from "@/components/chat/EvidenceTimeBand";
import Composer from "@/components/chat/Composer";
import {
  Claims, CompareTableView, EvidenceModal, Fold, FinalMeta, GraphView, MemoryBriefCard,
  MemoryLocModal, OutlineView, Pipeline, hasBriefContent, type EvidenceLoc,
} from "@/components/chat/AnswerParts";
import { AGENT_LABEL, AGENT_OPTIONS, isFailedFinal, secName } from "@/components/chat/chat-shared";

interface Turn {
  question: string;
  answer: string;
  thinking: string;        // 深度思考流（reasoning_delta 累加；空=未开启/降级）
  thinkingActive: boolean; // 思考进行中（首个正文 delta 到达即 false）
  thinkingMs?: number;     // 思考用时（前端实测：首 reasoning → 首 delta）
  trace: TraceCard[];
  retrieval: { channels: string[]; hits: Hit[] } | null;
  final: FinalEvent | null;
  threadId?: string;   // 断点续跑/停止生成：meta 事件先行下发（无需等 final）
  failed?: boolean;    // 图级执行失败（可恢复）
  tl: TLEvent[];       // 协议 v1.1：有序时间线事件流（右侧 TracePanel 数据源）
}

/** 分级作答折叠（v2.3.0 UI）：把「未能回答的部分」小节从正文切出，final 后折叠成
 *  chip（默认收起、点击展开）——主体回答一屏可读；流式期照常全量显示不跳变。 */
const UNANSWERED_HEAD = /(?:^|\n)\s*(?:#{1,6}\s*)?\**\s*未能回答的部分\s*\**\s*[:：]?[ \t]*(?=\n|$)/;

function splitUnanswered(text: string): { main: string; tail: string | null } {
  const m = text.match(UNANSWERED_HEAD);
  if (!m || m.index === undefined) return { main: text, tail: null };
  return { main: text.slice(0, m.index).trimEnd(), tail: text.slice(m.index).trim() };
}

const THINK_KEY = "meridian_think_enabled";

/** 时间线事件追加：ask 更新最后一轮，resume 按索引更新。 */
function appendTL(t: Turn[], i: number, kind: TLEvent["kind"], data: TLEvent["data"]): Turn[] {
  const c = [...t];
  if (c[i]) c[i] = { ...c[i], tl: [...c[i].tl, { kind, data }] };
  return c;
}

/** 流式合帧缓冲：reasoning/delta 高密度到达时 ~50ms 批量应用，防全页重渲染风暴。 */
interface StreamAcc {
  idx: number;
  thinking: string;      // 思考流全量（替换式）
  answer: string;        // 正文增量（追加式，应用后清零）
  applied: string;       // 已写入 turn.answer 的正文累计（final 判断「是否采用整文」用）
  thinkingActive: boolean;
  thinkStart: number | null;
  answerStart: number | null;
}

const emptyAcc = (idx: number): StreamAcc => ({
  idx, thinking: "", answer: "", applied: "", thinkingActive: false,
  thinkStart: null, answerStart: null,
});

export default function ChatScreen() {
  const [papers, setPapers] = useState<Paper[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [capHint, setCapHint] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [showScope, setShowScope] = useState(false);
  const [traceOpen, setTraceOpen] = useState(false);   // Trace 右侧抽屉（localStorage 持久化，默认收起）
  const [agent, setAgent] = useState("auto");          // UI 强制指定 Agent（auto=自动路由）
  const [evidence, setEvidence] = useState<EvidenceLoc | null>(null);  // 引用点击 → 原文浮层
  // 模块七：开场研究简报卡 + [M#] 会话回放浮层（编号空间与 E# 独立）
  const [memBrief, setMemBrief] = useState<MemoryBriefEvent | null>(null);
  const [memLoc, setMemLoc] = useState<{ mid: string; a: MemoryAnchor } | null>(null);
  // ChatGLM 模式：会话侧栏 + per-request 深度思考开关
  const [conversations, setConversations] = useState<ConversationInfo[]>([]);
  const [activeConvId, setActiveConvId] = useState("");
  const [thinkEnabled, setThinkEnabled] = useState(true);
  const island = useIsland();
  const { docMode, setDocMode } = useShell();
  const isGeneral = docMode === "general";
  const docModeParam = isGeneral ? "general" as const : "paper" as const;
  const msgsRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const accRef = useRef<StreamAcc>(emptyAcc(-1));
  const flushTimer = useRef<number | null>(null);
  const smoothRef = useRef<{ pending: string; raf: number | null; last: number }>(
    { pending: "", raf: null, last: 0 });

  /** 普通模式 Agent 子集（与后端 GENERAL_FORCED_AGENTS 对齐：无 Graph/Writer）。 */
  const agentOptions = useMemo(
    () => (isGeneral
      ? AGENT_OPTIONS.filter((o) => ["auto", "reader", "compare", "viz"].includes(o.value))
      : AGENT_OPTIONS),
    [isGeneral]);

  // 模式切换时若残留学术专属 Agent 强制值 → 回自动路由（与后端白名单一致）
  useEffect(() => {
    setAgent((a) => (isGeneral && ["graph", "writer"].includes(a) ? "auto" : a));
  }, [isGeneral]);

  /** §4.1 演示问题卡:按当前选中论文动态选择(Attention→专属三题;多篇→对比题优先)。 */
  const demoQuestions = useMemo(() => {
    if (isGeneral) {
      return selected.size > 1
        ? ["对比这两份文档的异同", "哪一份更适合入门？", "两份文档的术语有何差异？"]
        : ["这份文档的核心内容是什么？", "第一章讲了哪些关键概念？", "帮我总结这份文档的结构"];
    }
    if (selected.size > 1) {
      return ["对比这几篇论文的核心差异", "这些论文共同引用了哪些方法？", "哪一篇的实验设置最完整？"];
    }
    const t = (papers.find((p) => selected.has(p.id))?.title ?? "").toLowerCase();
    const isAttention = t.includes("attention is all you need")
      || (t.includes("attention") && t.includes("transform"));
    return isAttention
      ? ["模型用了多少块 GPU？", "BLEU 分数是多少？", "对比这篇论文的预训练目标"]
      : ["这篇论文的核心方法是什么？", "实验用了什么数据集和指标？", "主要结论和局限是什么？"];
  }, [selected, papers, isGeneral]);

  /** 打开原文溯源浮层：anchor 缺失（无锚点数据）时静默忽略。 */
  const showEvidence = (eid?: string, anchor?: Anchor, quote?: string) => {
    if (!anchor) return;
    setEvidence({ eid, anchor, quote });
  };

  /** 模块七：[M#] 点击 → 会话轮次回放浮层（"你当时说了什么"）。 */
  const showMemory = (mid?: string, anchors?: Record<string, MemoryAnchor>) => {
    if (!mid || !anchors) return;
    const a = anchors[mid];
    if (a) setMemLoc({ mid, a });
  };

  const refreshConversations = () => {
    listConversations(50, true, docModeParam).then(setConversations)
      .catch(() => { /* 后端未起时静默 */ });
  };

  // 挂载：恢复上次会话（ChatGLM 行为，按模式隔离）+ 会话列表 + Trace 抽屉状态持久化。
  // 旧版单键迁移：meridian_conversation_id → 专业模式键（一次性、幂等）
  useEffect(() => {
    const legacy = localStorage.getItem("meridian_conversation_id");
    if (legacy && !localStorage.getItem(convKeyFor("paper"))) {
      localStorage.setItem(convKeyFor("paper"), legacy);
    }
    localStorage.removeItem("meridian_conversation_id");
    refreshConversations();
    const savedConv = localStorage.getItem(convKeyFor(docModeParam)) ?? "";
    const savedThink = localStorage.getItem(THINK_KEY);
    if (savedThink != null) setThinkEnabled(savedThink === "1");
    setTraceOpen(localStorage.getItem("meridian:trace-open") === "1");
    if (savedConv) {
      setActiveConvId(savedConv);
      void loadConversation(savedConv);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 模块七：开场研究简报（挂载取用户级；切换会话取会话级。SSE memoryBrief 为实时主通道，
  // 此处为直开 /chat 不发问时的静态通道；失败静默——简报是增强不是依赖）
  useEffect(() => {
    postMemoryBrief(activeConvId).then(setMemBrief).catch(() => { /* 后端未起时静默 */ });
  }, [activeConvId]);

  // 模式切换 → 切换到该模式的活跃会话（无则清空为新对话）；busy 中不切防打断流式
  const modeInitRef = useRef(false);
  useEffect(() => {
    if (!modeInitRef.current) { modeInitRef.current = true; return; }
    if (busy) return;
    const savedConv = localStorage.getItem(convKeyFor(docModeParam)) ?? "";
    setActiveConvId(savedConv);
    if (savedConv) void loadConversation(savedConv);
    else {
      setTurns([]);
      setQuestion("");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docModeParam]);

  // 全局侧栏 ↔ 问答页协调（window CustomEvent，见 AppShell 事件契约）：
  // conv-new=就地新建 / conv-open=打开指定会话 / conv-deleted=活跃会话被删 / conv-refresh=侧栏改名删除后同步标题
  useEffect(() => {
    const onNew = () => newConversation();
    const onOpen = (e: Event) => {
      const id = (e as CustomEvent<{ id: string }>).detail?.id;
      if (id) openConversation(id);
    };
    const onDeleted = (e: Event) => {
      const id = (e as CustomEvent<{ id: string }>).detail?.id;
      if (id && id === activeConvId) newConversation();
    };
    const onRefresh = () => refreshConversations();
    window.addEventListener("meridian:conv-new", onNew);
    window.addEventListener("meridian:conv-open", onOpen);
    window.addEventListener("meridian:conv-deleted", onDeleted);
    window.addEventListener("meridian:conv-refresh", onRefresh);
    return () => {
      window.removeEventListener("meridian:conv-new", onNew);
      window.removeEventListener("meridian:conv-open", onOpen);
      window.removeEventListener("meridian:conv-deleted", onDeleted);
      window.removeEventListener("meridian:conv-refresh", onRefresh);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeConvId, busy]);

  const flipTrace = () => setTraceOpen((v) => {
    localStorage.setItem("meridian:trace-open", v ? "0" : "1");
    return !v;
  });

  /** 加载会话历史：chat_threads 轮次 + 逐轮回放还原 final 元数据（claims/anchors 等）。 */
  async function loadConversation(convId: string) {
    let recs: TurnRecord[] = [];
    try {
      recs = await getConversationTurns(convId);
    } catch {
      return;   // 会话不存在（旧 localStorage 残留）→ 保持空态
    }
    const hydrated = await Promise.all(recs.map(async (r) => {
      const turn: Turn = { question: r.question, answer: r.answer || "", trace: [],
        retrieval: null, final: null, tl: [], thinking: "", thinkingActive: false,
        threadId: r.thread_id, failed: r.status === "failed" };
      if (r.status === "done" || r.status === "failed") {
        const tr = await fetchQaTraceOrNull(r.thread_id);
        const fin = tr?.events.find((e) => e.kind === "final")?.data as unknown as FinalEvent | undefined;
        if (fin) {
          turn.final = { ...fin, thread_id: r.thread_id, conversation_id: convId };
          turn.answer = fin.answer || r.answer || "";
          turn.failed = isFailedFinal(fin);
        }
        // 合并记账后的思维链（回放里连续 reasoning_delta 已由后端合并）
        const think = (tr?.events ?? [])
          .filter((e) => e.kind === "reasoning_delta")
          .map((e) => String((e.data as { text?: string }).text ?? "")).join("");
        if (think) turn.thinking = think;
      }
      return turn;
    }));
    setTurns(hydrated);
  }

  // 深链自动切模式只处理一次：防止与用户手动切换模式互相拉扯
  const handledPaperRef = useRef<string | null>(null);
  useEffect(() => {
    // 双模式：只列当前模式的文档；?paper= 指向另一类型文档时跟随其类型切模式（深链兼容）
    listPapers(false, docModeParam).then((ps) => {
      const fromUrl = new URLSearchParams(window.location.search).get("paper");
      const inList = !!fromUrl && ps.some((p) => p.id === fromUrl);
      if (fromUrl && !inList && handledPaperRef.current !== fromUrl) {
        handledPaperRef.current = fromUrl;
        getPaper(fromUrl).then((p) => {
          if (p?.doc_type === "general" && !isGeneral) setDocMode("general");
          else if (p?.doc_type !== "general" && isGeneral) setDocMode("scholar");
        }).catch(() => { /* 文档不存在时保持现状 */ });
      }
      setPapers(ps);
      const parsed = ps.filter((p) => p.parsed);
      const init = fromUrl && inList ? [fromUrl] : parsed.slice(0, 1).map((p) => p.id);
      setSelected(new Set(init));
    });
  }, [docModeParam, isGeneral, setDocMode]);

  // 智能跟随：仅当用户本就贴在底部附近时才跟随新内容滚动；发新问题（轮次增加）强制聚焦；
  // 用户上翻阅读时不拽回（ChatGLM 同款），由悬浮「↓」按钮一键回底。
  const atBottomRef = useRef(true);
  const prevTurnsLenRef = useRef(0);
  const [showJump, setShowJump] = useState(false);
  useEffect(() => {
    const el = msgsRef.current;
    if (!el) return;
    const grew = turns.length > prevTurnsLenRef.current;
    prevTurnsLenRef.current = turns.length;
    if (grew || atBottomRef.current) {
      el.scrollTo({ top: el.scrollHeight });
    }
  }, [turns]);

  // ---- 流式合帧：~50ms 批量应用 reasoning/delta，final/catch/finally 强制 flush ----

  const applyAcc = () => {
    const a = accRef.current;
    if (a.idx < 0) return;
    const idx = a.idx;
    // 关键：updater 被 React 延迟执行（并发调度/微任务），绝不能让它读可变 ref——
    // 否则同步执行的 a.answer = "" 会先于 updater 跑，读到的缓冲已清空 → delta 全丢，
    // 正文憋到 final 一次性吐出。先取快照、再清缓冲、updater 闭包只碰快照（纯函数）。
    const thinking = a.thinking;
    const chunk = a.answer;
    const active = a.thinkingActive;
    const ms = (a.answerStart != null && a.thinkStart != null)
      ? a.answerStart - a.thinkStart : undefined;
    a.applied += chunk;
    a.answer = "";
    setTurns((t) => {
      const c = [...t];
      const turn = c[idx];
      if (!turn) return t;
      c[idx] = {
        ...turn,
        thinking,
        answer: turn.answer + chunk,
        thinkingActive: active,
        thinkingMs: ms ?? turn.thinkingMs,
      };
      return c;
    });
  };

  const scheduleFlush = () => {
    if (flushTimer.current != null) return;
    flushTimer.current = window.setTimeout(() => {
      flushTimer.current = null;
      applyAcc();
    }, 50);
  };

  const flushNow = () => {
    if (flushTimer.current != null) {
      window.clearTimeout(flushTimer.current);
      flushTimer.current = null;
    }
    applyAcc();
  };

  /** 正文平滑渲染：方舟网关对短/固定格式回答会把 content 段憋完一次性推送（实测 40 帧
   * 挤在 1ms 内到达，长回答则逐帧流式）——逐帧直渲会表现为「一次性吞吐」。delta 进平滑
   * 队列，按真实时间（dt）自适应出队：积压约 1.5 秒排完。时间驱动而非帧驱动——后台标签
   * rAF 被节流到 1fps 时 dt 变大、单帧多出队，排空节奏不变。正常逐 token 流式时队列近
   * 空、逐字透传零感知。ChatGLM 前端同款平滑层。 */
  const drainSmooth = () => {
    const s = smoothRef.current;
    const a = accRef.current;
    if (a.idx < 0 || !s.pending) {
      s.raf = null;
      return;
    }
    const now = performance.now();
    const dt = Math.min(Math.max(now - s.last, 8), 500);   // 首帧/长停顿钳制，防一次吐全量
    s.last = now;
    const chunk = Math.max(1, Math.ceil((s.pending.length / 1500) * dt));
    a.answer += s.pending.slice(0, chunk);
    s.pending = s.pending.slice(chunk);
    applyAcc();
    s.raf = requestAnimationFrame(drainSmooth);
  };

  const startSmooth = () => {
    if (smoothRef.current.raf == null) {
      smoothRef.current.last = performance.now();
      smoothRef.current.raf = requestAnimationFrame(drainSmooth);
    }
  };

  const stopSmooth = () => {
    if (smoothRef.current.raf != null) {
      cancelAnimationFrame(smoothRef.current.raf);
      smoothRef.current.raf = null;
    }
    smoothRef.current.pending = "";
  };

  /** 会话标识：当前模式的会话，无则生成并持久化（「新对话」首次提问时落库）。 */
  const conversationId = () => {
    if (activeConvId) return activeConvId;
    const id = uuid();   // 非 secure 上下文（HTTP 部署）下 crypto.randomUUID 不存在
    setActiveConvId(id);
    localStorage.setItem(convKeyFor(docModeParam), id);
    return id;
  };

  const flipThink = () => {
    setThinkEnabled((v) => {
      localStorage.setItem(THINK_KEY, v ? "0" : "1");
      return !v;
    });
  };

  const ask = async (override?: string) => {
    const q = (typeof override === "string" ? override : question).trim();
    if (!q || busy) return;
    setQuestion("");
    if (taRef.current) taRef.current.style.height = "auto";
    setShowScope(false);
    setBusy(true);
    const t0 = performance.now();
    stopSmooth();
    accRef.current = emptyAcc(turns.length);
    const turn: Turn = { question: q, answer: "", thinking: "", thinkingActive: false,
      trace: [], retrieval: null, final: null, tl: [] };
    setTurns((t) => [...t, turn]);
    try {
      await streamChat(q, Array.from(selected), {
        guardrail: (d) => setCapHint(String(d.message ?? "")),
        meta: (d) => setTurns((t) => {
          const c = [...t];
          const i = c.length - 1;
          if (c[i]) c[i] = { ...c[i], threadId: d.thread_id };
          return c;
        }),
        memoryBrief: (d) => setMemBrief(d),   // 模块七：开场简报实时刷新（meta 后直发）
        trace: (card) => setTurns((t) => {
          const c = [...t];
          const i = c.length - 1;
          c[i] = { ...c[i], trace: [...c[i].trace, card] };
          return appendTL(c, i, "trace", card);
        }),
        plan: (d) => setTurns((t) => appendTL(t, t.length - 1, "plan", d)),
        toolCall: (d) => setTurns((t) => appendTL(t, t.length - 1, "tool_call", d)),
        toolResult: (d) => setTurns((t) => appendTL(t, t.length - 1, "tool_result", d)),
        evidence: (d) => setTurns((t) => appendTL(t, t.length - 1, "evidence", d)),
        verifier: (d) => setTurns((t) => appendTL(t, t.length - 1, "verifier", d)),
        retrieval: (d) => setTurns((t) => {
          const c = [...t]; c[c.length - 1] = { ...c[c.length - 1], retrieval: d }; return c;
        }),
        reasoningDelta: (text) => {
          const a = accRef.current;
          if (a.thinkStart == null) a.thinkStart = performance.now();
          a.thinking += text;
          a.thinkingActive = true;
          scheduleFlush();
        },
        delta: (text) => {
          const a = accRef.current;
          if (a.answerStart == null) {
            a.answerStart = performance.now();
            a.thinkingActive = false;   // 正文首字 → 自动收起思考（ThinkingBlock 联动）
          }
          smoothRef.current.pending += text;   // 进平滑队列，rAF 逐帧渲染
          startSmooth();
        },
        final: (d) => {
          flushNow();
          // final 整文覆盖已打出的正文时（下方 a/b 两种情形），平滑队列里尚未打出的字符已含在
          // d.answer 里——必须清空，否则队列继续出队会把同一段文字再追加一遍（帧挤在一起 +
          // final 紧随其后时，回答尾部出现一份原始 Markdown 副本）
          const typed = accRef.current.applied;
          if (!typed || d.answer.startsWith(typed)) smoothRef.current.pending = "";
          // Toast 在 updater 之外发：setTurns 的 updater 必须是纯函数（渲染期 setState 会触发
          // React「Cannot update a component while rendering a different component」告警）
          const failed = isFailedFinal(d);
          const secs = Math.round((performance.now() - t0) / 1000);
          island.emit(failed
            ? { key: "qa", kind: "info", title: "图执行中断", detail: "断点已保存,可从失败节点恢复" }
            : { key: "qa", kind: "success", title: `问答完成 · 用时 ${secs}s`,
                detail: `论断 ${d.claims?.length ?? 0} 条已逐条校验` });
          setTurns((t) => {
            const c = [...t];
            const i = c.length - 1;
            const cur = c[i]?.answer ?? "";
            // 正文对齐（纯函数，updater 内完成）：
            // a) 流式无内容（抽取式/拒答直达）→ 用 final 全文；
            // b) final 以流式为前缀（如拒答轮 final 追加「最接近证据块」）→ 用 final，
            //    React DOM diff 下前缀不变、仅追加尾块，视觉自然；
            // c) 校验改写且非前缀（仅剔除无效引用标记）→ 保留已渲染流式文本。
            const answer = !cur ? d.answer
              : d.answer.startsWith(cur) ? d.answer
              : cur;
            c[i] = {
              ...c[i],
              answer,
              thinkingActive: false,   // final 到达 → 思考必然结束（无 delta 的拒答/抽取式轮也正确收起）
              trace: d.trace?.length ? d.trace : c[i].trace,
              final: d,
              threadId: d.thread_id ?? c[i].threadId,
              failed,
            };
            return c;
          });
        },
      }, conversationId(), agent, docModeParam, thinkEnabled);
    } catch (e) {
      flushNow();
      island.emit({ key: "qa", kind: "error", title: "问答请求失败",
        detail: e instanceof Error ? e.message : String(e) });
      setTurns((t) => {
        const c = [...t];
        c[c.length - 1] = {
          ...c[c.length - 1],
          answer: c[c.length - 1].answer + `\n[请求失败：${e instanceof Error ? e.message : e}]`,
        };
        return c;
      });
    } finally {
      flushNow();
      // 注意：不重置 accRef——final 后 idx 仍需保持有效（下次 ask/resume 启动时才重建）；
      // 平滑队列仅在 final 整文被采用时清空（见 final 处理），final 改写不采用时继续排空
      setBusy(false);
      refreshConversations();
      window.dispatchEvent(new CustomEvent("meridian:conv-refresh"));   // 全局侧栏「最近对话」同步
    }
  };

  /** 继续执行：从最近 checkpoint 恢复失败线程，按索引更新原 Turn（不追加）。 */
  const resumeTurn = async (ti: number) => {
    const turn = turns[ti];
    if (!turn?.threadId || busy) return;
    setBusy(true);
    stopSmooth();
    accRef.current = emptyAcc(ti);
    setTurns((t) => {   // 先清空该轮，防恢复重放 delta 造成文本串接
      const c = [...t];
      c[ti] = { ...c[ti], answer: "", thinking: "", thinkingActive: false, thinkingMs: undefined,
        trace: [], retrieval: null, final: null, tl: [] };
      return c;
    });
    try {
      await resumeChat(turn.threadId, {
        trace: (card) => setTurns((t) => {
          const c = [...t];
          if (c[ti]) c[ti] = { ...c[ti], trace: [...c[ti].trace, card] };
          return appendTL(c, ti, "trace", card);
        }),
        plan: (d) => setTurns((t) => appendTL(t, ti, "plan", d)),
        toolCall: (d) => setTurns((t) => appendTL(t, ti, "tool_call", d)),
        toolResult: (d) => setTurns((t) => appendTL(t, ti, "tool_result", d)),
        evidence: (d) => setTurns((t) => appendTL(t, ti, "evidence", d)),
        verifier: (d) => setTurns((t) => appendTL(t, ti, "verifier", d)),
        retrieval: (d) => setTurns((t) => {
          const c = [...t]; if (c[ti]) c[ti] = { ...c[ti], retrieval: d }; return c;
        }),
        reasoningDelta: (text) => {
          const a = accRef.current;
          if (a.thinkStart == null) a.thinkStart = performance.now();
          a.thinking += text;
          a.thinkingActive = true;
          scheduleFlush();
        },
        delta: (text) => {
          const a = accRef.current;
          if (a.answerStart == null) {
            a.answerStart = performance.now();
            a.thinkingActive = false;
          }
          smoothRef.current.pending += text;
          startSmooth();
        },
        final: (d) => {
          flushNow();
          // 同 ask：final 整文覆盖已打出正文时清空平滑队列，防队列继续出队追加重复文字
          const typed = accRef.current.applied;
          if (!typed || d.answer.startsWith(typed)) smoothRef.current.pending = "";
          setTurns((t) => {
            const c = [...t];
            if (c[ti]) {
              const cur = c[ti].answer;
              const answer = !cur ? d.answer
                : d.answer.startsWith(cur) ? d.answer
                : cur;
              c[ti] = {
                ...c[ti],
                answer,
                thinkingActive: false,   // 同 ask：final 即思考结束
                trace: d.trace?.length ? d.trace : c[ti].trace,
                final: d,
                threadId: d.thread_id ?? c[ti].threadId,
                failed: isFailedFinal(d),
              };
            }
            return c;
          });
        },
      });
    } catch (e) {
      flushNow();
      setTurns((t) => {
        const c = [...t];
        if (c[ti]) c[ti] = {
          ...c[ti],
          answer: c[ti].answer + `\n[恢复请求失败：${e instanceof Error ? e.message : e}]`,
        };
        return c;
      });
    } finally {
      flushNow();
      setBusy(false);
      refreshConversations();
    }
  };

  /** 停止生成（ChatGLM ■）：后端协作中断 → responder 以已生成部分收尾（guardrail=user_stopped），
   * final/done 正常到达，流自然结束——无需前端断连，已显示内容照常完成逐论断校验。 */
  const stopGeneration = () => {
    const tid = turns[turns.length - 1]?.threadId;
    if (!tid) return;
    stopChat(tid).catch(() => {
      island.emit({ key: "qa", kind: "error", title: "停止失败", detail: "线程不存在或已结束" });
    });
  };

  // ---- 会话管理 ----

  const newConversation = () => {
    if (busy) return;
    setActiveConvId("");
    localStorage.removeItem(convKeyFor(docModeParam));
    setTurns([]);
    setQuestion("");
  };

  const openConversation = (convId: string) => {
    if (busy || !convId || convId === activeConvId) return;
    setActiveConvId(convId);
    localStorage.setItem(convKeyFor(docModeParam), convId);
    setTurns([]);
    void loadConversation(convId);
  };

  /** 重新生成（ChatGLM ↻）：移除该轮后以原问题重问（后端自然产生新 thread）。 */
  const regenerate = (ti: number) => {
    if (busy) return;
    const q = turns[ti]?.question;
    if (!q) return;
    setTurns((t) => t.filter((_, i) => i !== ti));
    void ask(q);
  };

  const copyAnswer = async (turn: Turn) => {
    const text = turn.final?.answer ?? turn.answer;
    const ok = await copyText(text);   // HTTP 部署下自动降级 execCommand
    island.emit(ok
      ? { key: "qa", kind: "success", title: "已复制到剪贴板" }
      : { key: "qa", kind: "error", title: "复制失败", detail: "剪贴板不可用" });
  };

  const lastTurn = turns[turns.length - 1];
  const scopeTitle = selected.size === 0
    ? (isGeneral ? "未选择文档" : "未选择论文")
    : selected.size === 1
      ? papers.find((p) => selected.has(p.id))?.title.slice(0, 24) ?? (isGeneral ? "1 份文档" : "1 篇论文")
      : isGeneral ? `${selected.size} 份文档` : `${selected.size} 篇论文`;
  const convTitle = conversations.find((c) => c.id === activeConvId)?.title
    ?? (lastTurn ? lastTurn.question.slice(0, 30) : "溯源问答");


  const dockEl = (
    <Composer
      question={question} onQuestion={setQuestion}
      placeholder={isGeneral ? "对选中的文档提问，每句回答可溯源到原文…" : "对选中的论文提问，每句回答可溯源到原文…"}
      busy={busy}
      canSend={selected.size > 0}
      textareaRef={taRef}
      thinkEnabled={thinkEnabled} onFlipThink={flipThink}
      scopeTitle={scopeTitle}
      scopeLabel={selected.size > 0 ? `已选 ${selected.size} 篇` : "全部文献"}
      scopeOpen={showScope} onScopeOpen={setShowScope}
      scopePickText={isGeneral ? "选择参与检索的文档" : "选择参与检索的论文"}
      scopeEmptyText={isGeneral ? "文档库为空，先去上传 PDF。" : "文献库为空，先去上传 PDF。"}
      papers={papers} selected={selected}
      onToggleSelected={(pid, checked) => setSelected((s) => {
        const n = new Set(s);
        if (checked) {
          if (n.size >= 8) {           // 前端钳制：选文上限 ≤8（与后端护栏一致）
            setCapHint("选文上限 8 篇，已停止勾选（超出部分不参与检索）");
            return n;
          }
          n.add(pid);
        } else {
          n.delete(pid);
        }
        setCapHint("");
        return n;
      })}
      agent={agent} onAgent={setAgent} agentOptions={agentOptions}
      onSend={() => ask()} onStop={stopGeneration}
    />
  );

  const home = turns.length === 0;   // 空态：问候语 + 居中输入框 + 建议问法
  const hasBrief = hasBriefContent(memBrief);   // 研究简报卡是否渲染（决定首页问候区定位方式）（lastTurn 见上）

  return (
    <div className={`chat-shell${home ? " chat-home" : ""}${!home && traceOpen ? " with-trace" : ""}`}>
      <div className="chat-main">
        {/* 顶栏（有线程时）：居中会话标题 + 右侧追溯开关；空态不渲染 */}
        {!home && (
          <div className="topbar">
            <span className="topbar-title-center" title={convTitle}>{convTitle}</span>
            <span className="ev-head-spacer" />
            <button type="button" className={`icon-btn${traceOpen ? " on" : ""}`} data-testid="trace-toggle"
              onClick={flipTrace} aria-pressed={traceOpen} aria-label="Agent Trace 时间线"
              title="Agent Trace 时间线（执行步骤实时点亮）">
              <Activity size={16} />
            </button>
          </div>
        )}

        <div className="chat-body">
          <div className="chat-col">
            <div className="msgs" ref={msgsRef}
              onScroll={() => {
                const el = msgsRef.current;
                if (!el) return;
                const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 90;
                atBottomRef.current = atBottom;
                setShowJump(!atBottom && el.scrollHeight > el.clientHeight + 60);
              }}>
              <div className={`msgs-inner${home && hasBrief ? " has-brief" : ""}`}>
                {capHint && (
                  <div className="chat-cap-hint">
                    <span className="chip warn" title="选文/截断提示">{capHint}</span>
                  </div>
                )}
                {/* 模块七：开场研究简报卡（memory_brief SSE / 挂载取数；空载荷不渲染）。
                    线程内折叠成一行摘要置于消息流顶部；首页展开排在问候区之后——首屏留给「问候 + 输入框 + 建议」 */}
                {!home && (
                  <MemoryBriefCard brief={memBrief} collapsed
                    onReplay={(mid, a) => setMemLoc({ mid, a })} />
                )}
                {home && (
                  <div className="chat-hero" data-testid="chat-empty">
                    <h1 className="chat-hero-brand">
                      你好，我是 <span className="chat-hero-name">Meridian</span>
                    </h1>
                    <p className="chat-hero-sub">
                      {isGeneral ? "对任意 PDF 文档提问，每句回答可溯源到原文" : "对库内论文提问，每句回答可溯源到原文"}
                    </p>
                    {dockEl}
                    <div className="chat-suggest">
                      {demoQuestions.map((q, i) => (
                        <button key={i} type="button" className="suggest-item" data-testid={`demo-q-${i}`}
                          onClick={() => { setQuestion(q); ask(q); }}>
                          <Chat size={16} />
                          <span>{q}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {home && (
                  <MemoryBriefCard brief={memBrief}
                    onReplay={(mid, a) => setMemLoc({ mid, a })} />
                )}
                {turns.map((turn, ti) => (
                  <div key={ti} className="turn">
                    <div className="msg user"><div className="msg-bubble">{turn.question}</div></div>
                    <div className="msg bot">
                      <div className="bot-head">
                        <span className="bot-avatar" aria-hidden><LogoMark size={14} /></span>
                        <span className="bot-name">Meridian</span>
                        {turn.final?.agent && (
                          <span className="badge ok">{AGENT_LABEL[turn.final.agent] ?? turn.final.agent}</span>
                        )}
                      </div>
                      {turn.trace.length > 0 && <Pipeline cards={turn.trace} done={!!turn.final} />}
                      {turn.retrieval && turn.retrieval.hits.length > 0 && (
                        <Fold title={`检索明细 · ${turn.retrieval.hits.length} 块`}>
                          {turn.retrieval.hits.slice(0, 5).map((h) => (
                            <div key={h.chunk_id} className="hit-row">
                              <b>p{h.page} §{secName(h.section_path)}</b>
                              {h.rerank ? ` · rerank ${h.rerank}` : h.rrf ? ` · RRF ${h.rrf}` : ` · ${h.score}`}
                              <br />{h.text.slice(0, 110)}…
                            </div>
                          ))}
                        </Fold>
                      )}
                      <ThinkingBlock text={turn.thinking} active={turn.thinkingActive}
                        ms={turn.thinkingMs} />
                      {turn.answer && (() => {
                        const { main, tail } = splitUnanswered(turn.answer);
                        const streaming = !turn.final
                          || (ti === turns.length - 1 && smoothRef.current.pending.length > 0);
                        const anchors = turn.final?.anchors;
                        const nMissing = tail ? (tail.match(/未明确说明/g) || []).length : 0;
                        return (
                        <div className="answer-card">
                          <MarkdownWithCitations
                            text={main}
                            anchors={anchors}
                            onEvidence={showEvidence}
                            onMemory={(mid) => showMemory(mid, turn.final?.memory_anchors)}
                            streaming={streaming} />
                          {tail && (streaming ? (
                            <MarkdownWithCitations
                              text={tail}
                              anchors={anchors}
                              onEvidence={showEvidence}
                              onMemory={(mid) => showMemory(mid, turn.final?.memory_anchors)}
                              streaming />
                          ) : (
                            <Fold title={`未能回答的部分（${nMissing} 条未明确说明）`}>
                              <MarkdownWithCitations
                                text={tail}
                                anchors={anchors}
                                onEvidence={showEvidence}
                                onMemory={(mid) => showMemory(mid, turn.final?.memory_anchors)} />
                            </Fold>
                          ))}
                          {turn.final?.compare_table && turn.final.compare_table.rows.length > 0 && (
                            <CompareTableView table={turn.final.compare_table}
                              anchors={turn.final.anchors} onEvidence={showEvidence} />
                          )}
                          {turn.final?.outline && turn.final.outline.sections.length > 0 && (
                            <OutlineView outline={turn.final.outline} />
                          )}
                          {turn.final?.graph_data && (turn.final.graph_data.metrics?.nodes.length ?? 0) > 0 && (
                            <GraphView graph={turn.final.graph_data} />
                          )}
                          {turn.final?.chart_spec && (turn.final.chart_spec.data?.length ?? 0) > 0 && (
                            <ChartView spec={turn.final.chart_spec} />
                          )}
                          {turn.final && (
                            <EvidenceTimeBand final={turn.final} papers={papers}
                              onEvidence={showEvidence} />
                          )}
                          {turn.final && <FinalMeta final={turn.final} />}
                        </div>
                        );
                      })()}
                      {turn.final && (
                        <div className={`msg-actions${ti === turns.length - 1 ? " is-visible" : ""}`}>
                          <button type="button" className="icon-btn xs" onClick={() => void copyAnswer(turn)}
                            title="复制回答" aria-label="复制回答">
                            <Copy size={16} />
                          </button>
                          {ti === turns.length - 1 && (
                            <button type="button" className="icon-btn xs" disabled={busy}
                              onClick={() => regenerate(ti)} title="重新生成" aria-label="重新生成">
                              <Refresh size={16} />
                            </button>
                          )}
                        </div>
                      )}
                      {turn.failed && turn.final?.resumable && turn.threadId && (
                        <div className="resume-bar">
                          <span className="badge warn"><AlertCircle size={12} />图执行中断 · 断点已保存</span>
                          <button type="button" className="chip clickable" disabled={busy}
                            onClick={() => resumeTurn(ti)}>
                            继续执行（从断点恢复，已完成步骤不重跑）
                          </button>
                        </div>
                      )}
                      {turn.final && <Claims claims={turn.final.claims}
                        anchors={turn.final.anchors} hits={turn.retrieval?.hits ?? []}
                        onEvidence={showEvidence} />}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* 有线程时输入框贴底（空态时由 hero 内渲染） */}
            {!home && (
              <div className="dock-wrap">
                {showJump && (
                  <button type="button" className="icon-btn outline msg-jump" aria-label="回到底部" title="回到底部"
                    onClick={() => {
                      atBottomRef.current = true;
                      setShowJump(false);
                      msgsRef.current?.scrollTo({ top: msgsRef.current.scrollHeight, behavior: "smooth" });
                    }}>
                    <ArrowDown size={16} />
                  </button>
                )}
                {dockEl}
              </div>
            )}
          </div>
        </div>

        {/* Trace 右侧浮层抽屉（topbar 图标唤出，默认收起；宽屏时主区让位，不遮挡消息） */}
        {!home && (
          <div className={`trace-drawer${traceOpen ? " open" : ""}`} data-testid="trace-drawer">
            <div className="trace-drawer-head">
              <b>Agent Trace</b>
              <span className={`chip ${lastTurn?.final ? "ok" : busy ? "accent" : "gray"}`}>
                {lastTurn?.final ? "已完成" : busy ? "执行中" : "待命"}
              </span>
              <span className="ev-head-spacer" />
              <button type="button" className="icon-btn sm" onClick={flipTrace} title="收起" aria-label="收起">
                <X size={16} />
              </button>
            </div>
            <div className="trace-drawer-body">
              <TracePanel tl={lastTurn?.tl ?? []} busy={busy} final={lastTurn?.final ?? null}
                onEvidence={(eid, a) => setEvidence({ eid, anchor: a })} />
            </div>
          </div>
        )}
      </div>
      {evidence && <EvidenceModal loc={evidence} onClose={() => setEvidence(null)} />}
      {memLoc && (
        <MemoryLocModal loc={memLoc}
          onOpenConv={(id) => { openConversation(id); setMemLoc(null); }}
          onClose={() => setMemLoc(null)} />
      )}
    </div>
  );
}

/** chart_spec → 问答图表（components/chat/ChartCard.tsx，纯 SVG 渲染）。 */
function ChartView({ spec }: { spec: ChartSpec }) {
  return <ChartCard spec={spec} />;
}
