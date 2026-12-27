"use client";

/**
 * 对话页（ChatScreen）：溯源问答的流式机器 + 消息流编排。
 * v4 结构：
 *   - 流式状态机 → features/chat/useChatStream（合帧/平滑/ask/resume/停止）
 *     ；Turn/切分/时间线纯函数 → features/chat/stream-acc（R11 外迁，行为逐字保留）
 *   - 输入框 → chat/Composer；回答附属部件 → chat/AnswerParts；共享常量 → chat/chat-shared
 *   - 外观由 app/styles/chat.css + markdown.css 承载（chatglm.cn 同款规格）
 */
import { useEffect, useMemo, useRef, useState } from "react";
import "katex/dist/katex.min.css";
import {
  Anchor, ChartSpec, ConversationInfo, MemoryAnchor, MemoryBriefEvent, Paper,
  TurnRecord,
  convKeyFor, copyText, uuid,
  fetchQaTraceOrNull, getConversationTurns, getPaper, listConversations, listPapers,
  postMemoryBrief,
} from "@/lib/api";
import {
  Activity, AlertCircle, ArrowDown, Chat, Copy, Refresh, X,
} from "@/components/icons";
import { HeroMoon, Wordmark } from "@/components/brand";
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
  MemoryLocModal, OutlineView, Pipeline, type EvidenceLoc,
} from "@/components/chat/AnswerParts";
import { AGENT_LABEL, AGENT_OPTIONS, lsGet, lsRemove, lsSet, secName } from "@/components/chat/chat-shared";
import { turnFromRecord, splitUnanswered, type Turn } from "@/features/chat/stream-acc";
import { useChatStream } from "@/features/chat/useChatStream";

// P2：思考档位持久化。新键存 auto/off/deep；旧布尔键 meridian_think_enabled 一次性迁移
// （true→deep、false→off，不改变老用户显式选择），无历史值时默认 auto。
const THINK_KEY = "meridian_think_effort";
const THINK_KEY_LEGACY = "meridian_think_enabled";
const THINK_EFFORTS = ["auto", "off", "deep"] as const;
export type ThinkEffort = typeof THINK_EFFORTS[number];
function loadThinkEffort(): ThinkEffort {
  const v = lsGet(THINK_KEY);
  if (v && (THINK_EFFORTS as readonly string[]).includes(v)) return v as ThinkEffort;
  const legacy = lsGet(THINK_KEY_LEGACY);   // 旧布尔迁移（幂等：读到即回写新键）
  if (legacy != null) return legacy === "1" ? "deep" : "off";
  return "auto";
}
/** 在途轮次（后端还在生成）的回源轮询间隔与上限：超过上限仍无终态 → 标为中断，不再空等。 */
const RUNNING_POLL_MS = 1500;
const RUNNING_POLL_MAX_MS = 10 * 60 * 1000;

export default function ChatScreen() {
  const [papers, setPapers] = useState<Paper[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [capHint, setCapHint] = useState("");
  const [question, setQuestion] = useState("");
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
  const [thinkEffort, setThinkEffort] = useState<ThinkEffort>("auto");
  const island = useIsland();
  const { docMode, setDocMode, modeReady } = useShell();
  const isGeneral = docMode === "general";
  const docModeParam = isGeneral ? "general" as const : "paper" as const;
  const msgsRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const [loadingConv, setLoadingConv] = useState(false);      // 会话历史骨架加载中：发送暂不可用
  const loadSeqRef = useRef(0);            // 会话加载序号：只接受最新一次加载的结果
  const aliveRef = useRef(true);
  const pollRef = useRef<number | null>(null);
  const runningRef = useRef<Set<string>>(new Set());   // 界面上标了「生成中」的线程
  const pendingNavRef = useRef<(() => void) | null>(null);   // busy 期间被拦下的导航动作
  // 会话历史加载期间被拦下的提问：加载一结束就替用户发出去（见 onSubmit）
  const pendingAskRef = useRef<{ q: string; replaceIndex?: number } | null>(null);

  const refreshConversations = () => {
    listConversations(50, true, docModeParam).then(setConversations)
      .catch(() => { /* 后端未起时静默 */ });
  };

  /** 会话标识：当前模式的会话，无则生成并持久化（「新对话」首次提问时落库）。 */
  const conversationId = () => {
    if (activeConvId) return activeConvId;
    const id = uuid();   // 非 secure 上下文（HTTP 部署）下 crypto.randomUUID 不存在
    setActiveConvId(id);
    lsSet(convKeyFor(docModeParam), id);
    return id;
  };

  // ---- 流式状态机（合帧/平滑/ask/resume/停止）：R11 外迁 features/chat/useChatStream ----
  const { turns, setTurns, busy, ask, resumeTurn, stopGeneration, pendingChars } =
    useChatStream({
      selected, agent, docMode: docModeParam, thinkEffort,
      conversationId, onGuardrail: setCapHint, onMemoryBrief: setMemBrief,
      refreshConversations,
    });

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

  useEffect(() => {
    aliveRef.current = true;   // StrictMode 的模拟卸载会置 false，重挂时复位
    return () => {
      aliveRef.current = false;
      if (pollRef.current != null) window.clearTimeout(pollRef.current);
    };
  }, []);

  /** 进入当前模式的活跃会话（无则空态）+ 会话列表 + 思考开关 / Trace 抽屉状态恢复。
   *  旧版单键迁移：meridian_conversation_id → 专业模式键（一次性、幂等） */
  const applyMode = () => {
    const legacy = lsGet("meridian_conversation_id");
    if (legacy && !lsGet(convKeyFor("paper"))) lsSet(convKeyFor("paper"), legacy);
    lsRemove("meridian_conversation_id");
    refreshConversations();
    setThinkEffort(loadThinkEffort());
    setTraceOpen(lsGet("meridian:trace-open") === "1");
    const savedConv = lsGet(convKeyFor(docModeParam)) ?? "";
    setActiveConvId(savedConv);
    setCapHint("");
    if (savedConv) void loadConversation(savedConv);
    else {
      cancelLoad();
      setTurns([]);
      setQuestion("");
    }
  };

  // 挂载 / 切模式 → applyMode。等 ShellProvider 把模式从 localStorage 恢复出来（modeReady）
  // 再执行：子组件的挂载 effect 先于 Provider 的 effect，恢复前一律是初值 scholar——
  // 普通模式用户每次打开都先按专业模式加载一遍（会话 / 文献各请求两次）再切回来。
  useEffect(() => {
    if (!modeReady) return;
    if (busy) { pendingNavRef.current = applyMode; return; }   // 流式中切模式：结束后补做
    applyMode();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docModeParam, modeReady]);

  // busy 结束后补做被拦下的动作（新建 / 切换会话 / 切模式）。此前这些入口在 busy 时直接
  // return，而侧栏已经清了高亮与指针——界面停在旧会话，下一次提问写进错的会话。
  useEffect(() => {
    if (busy || !pendingNavRef.current) return;
    const fn = pendingNavRef.current;
    pendingNavRef.current = null;
    fn();
  }, [busy]);

  // 会话历史加载结束：补发被延后的提问（见 onSubmit）
  useEffect(() => {
    if (busy || loadingConv || !pendingAskRef.current) return;
    const { q, replaceIndex } = pendingAskRef.current;
    pendingAskRef.current = null;
    onSubmit(q, replaceIndex);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busy, loadingConv]);

  // 模块七：开场研究简报（挂载取用户级；切换会话取会话级。SSE memoryBrief 为实时主通道，
  // 此处为直开 /chat 不发问时的静态通道；失败静默——简报是增强不是依赖）。
  // alive 守卫：快速连切会话时，晚到的旧会话简报不得覆盖新会话的（此前无防护会串卡）。
  useEffect(() => {
    let alive = true;
    postMemoryBrief(activeConvId)
      .then((d) => { if (alive) setMemBrief(d); })
      .catch(() => { /* 后端未起时静默 */ });
    return () => { alive = false; };
  }, [activeConvId]);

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
  }, [activeConvId, busy, loadingConv, docModeParam]);

  const flipTrace = () => setTraceOpen((v) => {
    lsSet("meridian:trace-open", v ? "0" : "1");
    return !v;
  });

  /** 作废在途的会话加载与轮询：晚到的结果一律丢弃，加载态复位。
   *  等着加载结束后补发的提问一并作废——用户已经去了别处，不再替他把那一问发出去。 */
  const cancelLoad = () => {
    pendingAskRef.current = null;
    loadSeqRef.current += 1;
    setLoadingConv(false);
    runningRef.current = new Set();
  };

  /** 把补全回放后的轮次按 thread_id 原位替换（不动其它轮：此刻可能有新问题在流式追加）。 */
  const replaceByThread = (pairs: ReadonlyArray<readonly [string, Turn]>) => {
    const byThread = new Map(pairs);
    setTurns((t) => t.map((x) => (x.threadId && byThread.get(x.threadId)) || x));
  };

  /** 终态轮次补回放（final 元数据 / 思维链 / 时间线）。 */
  async function hydrateFinished(convId: string, seq: number, recs: TurnRecord[]) {
    const pairs = await Promise.all(recs.map(async (r) =>
      [r.thread_id, turnFromRecord(r, await fetchQaTraceOrNull(r.thread_id), convId)] as const));
    if (!aliveRef.current || seq !== loadSeqRef.current) return;
    replaceByThread(pairs);
  }

  /** 在途轮次回源轮询：每 RUNNING_POLL_MS 拉一次（绕过缓存），拿到终态的轮次补回放，全部
   *  终态即停。seq 失效（用户已切走 / 重新加载）即静默退出。 */
  function schedulePoll(convId: string, seq: number, waited = 0) {
    if (pollRef.current != null) window.clearTimeout(pollRef.current);
    if (waited >= RUNNING_POLL_MAX_MS) {
      // 后端长时间没有落终态（进程被杀）：标为中断，不再空等
      const stale = runningRef.current;
      runningRef.current = new Set();
      setTurns((t) => t.map((x) => (x.threadId && stale.has(x.threadId)
        ? { ...x, running: false, answer: x.answer || "（生成中断：后端长时间未返回，未拿到回答。）" }
        : x)));
      return;
    }
    pollRef.current = window.setTimeout(async () => {
      pollRef.current = null;
      let recs: TurnRecord[] | null = null;
      try { recs = await getConversationTurns(convId, true); } catch { recs = null; }
      if (!aliveRef.current || seq !== loadSeqRef.current) return;
      if (!recs) { schedulePoll(convId, seq, waited + RUNNING_POLL_MS); return; }
      const watched = runningRef.current;
      const gone = [...watched].filter((id) => !recs!.some((r) => r.thread_id === id));
      const finished = recs.filter((r) => r.status !== "running" && watched.has(r.thread_id));
      runningRef.current = new Set(recs.filter((r) => r.status === "running").map((r) => r.thread_id));
      if (gone.length > 0) {   // 会话被删：这一轮不会再有终态
        setTurns((t) => t.map((x) => (x.threadId && gone.includes(x.threadId)
          ? { ...x, running: false, answer: x.answer || "（该轮记录已不存在。）" } : x)));
      }
      if (finished.length > 0) await hydrateFinished(convId, seq, finished);
      if (!aliveRef.current || seq !== loadSeqRef.current) return;
      if (runningRef.current.size === 0) { refreshConversations(); return; }
      schedulePoll(convId, seq, waited + RUNNING_POLL_MS);
    }, RUNNING_POLL_MS);
  }

  /** 加载会话历史：chat_threads 轮次 → 先落骨架（在途轮次标 running），再补回放。
   *  只接受最新一次加载的结果（loadSeqRef）：快速连点两个会话时，早到的响应不得覆盖
   *  后来的——此前无防护，侧栏高亮在 B、轮次却是 A。 */
  async function loadConversation(convId: string) {
    const seq = ++loadSeqRef.current;
    setLoadingConv(true);
    let recs: TurnRecord[] | null = null;
    try {
      recs = await getConversationTurns(convId);
    } catch {
      recs = null;   // 会话不存在（旧 localStorage 残留）→ 保持空态
    }
    if (!aliveRef.current || seq !== loadSeqRef.current) return;
    setLoadingConv(false);
    if (!recs) {
      runningRef.current = new Set();
      setTurns([]);
      return;
    }
    const skeleton = recs.map((r) => turnFromRecord(r, null, convId));
    runningRef.current = new Set(skeleton.filter((t) => t.running && t.threadId).map((t) => t.threadId as string));
    setTurns(skeleton);
    await hydrateFinished(convId, seq, recs);
    if (!aliveRef.current || seq !== loadSeqRef.current) return;
    if (runningRef.current.size > 0) schedulePoll(convId, seq);
  }

  // 深链自动切模式只处理一次：防止与用户手动切换模式互相拉扯
  const handledPaperRef = useRef<string | null>(null);
  useEffect(() => {
    if (!modeReady) return;   // 等模式恢复：否则普通模式会先按专业模式列一遍文献
    let alive = true;         // 快速连切模式：晚到的旧模式列表不得覆盖新的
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
      if (!alive) return;
      setPapers(ps);
      const parsed = ps.filter((p) => p.parsed);
      const init = fromUrl && inList ? [fromUrl] : parsed.slice(0, 1).map((p) => p.id);
      setSelected(new Set(init));
    }).catch(() => { /* 后端未起时静默 */ });
    return () => { alive = false; };
  }, [docModeParam, isGeneral, setDocMode, modeReady]);

  // 文献范围是一次性快照：还在后台解析的文档完成后要进到范围里，得定期回源
  // （此前只有文献库页与外壳在轮询，对话页的范围弹层永远停在提问那一刻）
  useEffect(() => {
    if (!papers.some((p) => !p.parsed)) return;
    const timer = window.setInterval(() => {
      listPapers(false, docModeParam).then((ps) => {
        setPapers(ps);
        // 库里第一份文档刚解析完：与挂载时同口径自动选上，输入框立即可用
        if (!papers.some((p) => p.parsed)) {
          const first = ps.find((p) => p.parsed);
          if (first) setSelected(new Set([first.id]));
        }
      }).catch(() => { /* 静默 */ });
    }, 6000);
    return () => window.clearInterval(timer);
  }, [papers, docModeParam]);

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

  /** 发问入口：UI 前置动作（清空输入框/重置高度/收起范围弹层）后交状态机。
   *  replaceIndex：重新生成——该轮被移除、新轮追加在末尾（后端自然产生新 thread）。
   *  发送按钮与 Enter 同口径。未勾选任何文献时照常发问：后端按「隐式全库 + 相关度
   *  自动收窄」处理并下发 doc_scope_pruned 提示（范围胶囊此时显示的也是「全部文献」；
   *  此前按钮禁用而 Enter 照发，同一状态两种结果）。会话历史加载中不发送：
   *  轮次骨架未落位就追加，流式缓冲的下标会错位。 */
  const onSubmit = (override?: string, replaceIndex?: number) => {
    const q = (typeof override === "string" ? override : question).trim();
    if (!q || busy) return;
    // 会话历史加载中：轮次骨架未落位就追加，流式缓冲的下标会错位——但也不能直接丢掉。
    // 此前这里直接 return：加载期页面先按空态渲染出建议问法卡，点了却无声无息
    // （文字留在输入框里，没有回答也没有提示），后端越慢越容易撞上。改为延后到加载结束再发。
    if (loadingConv) {
      pendingAskRef.current = { q, replaceIndex };
      return;
    }
    setQuestion("");
    if (taRef.current) taRef.current.style.height = "auto";
    setShowScope(false);
    void ask(q, replaceIndex);
  };

  const chooseThinkEffort = (v: ThinkEffort) => {
    setThinkEffort(v);
    lsSet(THINK_KEY, v);
  };

  // ---- 会话管理 ----
  // busy 期间的导航一律延后到本轮结束（pendingNavRef）：直接 return 的话，侧栏已经清了
  // 高亮与指针，界面却停在旧会话——下一次提问会写进错的会话。

  /** 真正执行的动作（不做 busy 守卫）：pendingNavRef 里只放它——busy 期间存入的闭包
   *  在补做阶段仍捕获旧 busy=true，若放受守卫的入口会再次入队导致导航永远挂起。 */
  const doNewConversation = () => {
    cancelLoad();
    setActiveConvId("");
    lsRemove(convKeyFor(docModeParam));
    setTurns([]);
    setQuestion("");
    setCapHint("");
  };
  const newConversation = () => {
    if (busy) { pendingNavRef.current = doNewConversation; return; }
    doNewConversation();
  };

  const doOpenConversation = (convId: string) => {
    if (!convId || convId === activeConvId) return;
    pendingAskRef.current = null;   // 用户自己换了会话：上一个会话里排队的提问不再代发
    setActiveConvId(convId);
    lsSet(convKeyFor(docModeParam), convId);
    setTurns([]);
    setCapHint("");
    void loadConversation(convId);
  };
  const openConversation = (convId: string) => {
    if (busy) { pendingNavRef.current = () => doOpenConversation(convId); return; }
    doOpenConversation(convId);
  };

  /** 重新生成（ChatGLM ↻）：移除该轮并以原问题重问，后端自然产生新 thread。
   *  移除与追加由 ask 在同一次更新里完成——分两次提交的话，流式缓冲按移除前的
   *  轮数建在下标 N、新轮落在 N-1，思考与正文增量全部落空。 */
  const regenerate = (ti: number) => {
    if (busy) return;
    const q = turns[ti]?.question;
    if (!q) return;
    onSubmit(q, ti);
  };

  const copyAnswer = async (turn: Turn) => {
    const text = turn.final?.answer ?? turn.answer;
    const ok = await copyText(text);   // HTTP 部署下自动降级 execCommand
    island.emit(ok
      ? { key: "qa", kind: "success", title: "已复制到剪贴板" }
      : { key: "qa", kind: "error", title: "复制失败", detail: "剪贴板不可用" });
  };

  const lastTurn = turns[turns.length - 1];
  // 在途 = 本页发起的流式，或重新进入会话时还原出的、后端仍在生成的轮次：二者都不再并发提问
  const inFlight = busy || turns.some((t) => t.running);
  const hasParsed = papers.some((p) => p.parsed);
  const scopeTitle = selected.size === 0
    ? (hasParsed ? "全部文献（未勾选，按相关度自动收窄）" : (isGeneral ? "文档库为空" : "文献库为空"))
    : selected.size === 1
      ? papers.find((p) => selected.has(p.id))?.title.slice(0, 24) ?? (isGeneral ? "1 份文档" : "1 篇论文")
      : isGeneral ? `${selected.size} 份文档` : `${selected.size} 篇论文`;
  const convTitle = conversations.find((c) => c.id === activeConvId)?.title
    ?? (lastTurn ? lastTurn.question.slice(0, 30) : "溯源问答");


  const dockEl = (
    <Composer
      question={question} onQuestion={setQuestion}
      placeholder={isGeneral ? "对选中的文档提问，每句回答可溯源到原文…" : "对选中的论文提问，每句回答可溯源到原文…"}
      busy={inFlight}
      disabled={loadingConv}
      canSend={hasParsed}
      textareaRef={taRef}
      thinkEffort={thinkEffort} onThinkEffort={chooseThinkEffort}
      scopeTitle={scopeTitle}
      scopeLabel={selected.size > 0
        ? (isGeneral ? `已选 ${selected.size} 份` : `已选 ${selected.size} 篇`)
        : (hasParsed ? "全部文献" : "暂无文献")}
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
      onSend={() => onSubmit()} onStop={stopGeneration}
    />
  );

  // 空态：问候语 + 居中输入框 + 建议问法。会话历史加载中不算空态——此前轮次还没回来就
  // 先按空态铺出整屏 hero（建议问法卡可点却发不出去），加载完再整屏跳成会话；
  // 现在加载期走会话布局 + 一行状态，落位后要么是会话、要么才是 hero
  const home = turns.length === 0 && !loadingConv;

  return (
    <div className={`chat-shell${home ? " chat-home" : ""}${!home && traceOpen ? " with-trace" : ""}`}>
      <div className="chat-main">
        {/* 顶栏（有线程时）：左对齐会话标题 + 右侧追溯开关；空态不渲染 */}
        {!home && (
          <div className="topbar">
            <span className="topbar-title" title={convTitle}>{convTitle}</span>
            <span className="ev-head-spacer" />
            <button type="button" className={`icon-btn${traceOpen ? " on" : ""}`} data-testid="trace-toggle"
              onClick={flipTrace} aria-pressed={traceOpen} aria-label="Agent Trace 时间线"
              title="Agent Trace 时间线（执行步骤实时点亮）">
              <Activity size={18} />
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
              <div className="msgs-inner">
                {loadingConv && (
                  <p className="chat-running" role="status">正在载入会话…</p>
                )}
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
                    {/* 月面字标：视觉字面是 Merıd·an（Newsreader 斜体），读屏与文本里保留 Meridian。
                        可读名称由 .sr-only 提供，字标本身不再报读（否则标题被念两遍） */}
                    <h1 className="chat-hero-brand">
                      <HeroMoon />
                      <span className="sr-only">Meridian</span>
                      <Wordmark decorative />
                    </h1>
                    <p className="chat-hero-sub">
                      {isGeneral ? "对任意 PDF 文档提问，每句回答可溯源到原文" : "读文献，建图谱，每个结论都有出处。"}
                    </p>
                    {dockEl}
                    <div className="chat-suggest">
                      {demoQuestions.map((q, i) => (
                        <button key={i} type="button" className="suggest-item" data-testid={`demo-q-${i}`}
                          onClick={() => { setQuestion(q); onSubmit(q); }}>
                          <Chat size={16} />
                          <span>{q}</span>
                        </button>
                      ))}
                    </div>
                    <p className="chat-legal">回答由 AI 生成，请核对引用原文</p>
                  </div>
                )}
                {home && (
                  <MemoryBriefCard brief={memBrief}
                    onReplay={(mid, a) => setMemLoc({ mid, a })} />
                )}
                {/* key 用稳定 id（threadId）：下标 key 在 regenerate 移除一轮后整体位移，
                    展开/复制等 per-turn UI 状态会串轮。local-${ti} 仅兜底在途轮（恒在末尾，
                    不会位移；meta 先行下发 threadId 后即换稳定 key）。 */}
                {turns.map((turn, ti) => (
                  <div key={turn.threadId ?? `local-${ti}`} className="turn">
                    <div className="msg user"><div className="msg-bubble">{turn.question}</div></div>
                    <div className="msg bot">
                      {turn.trace.length > 0 && <Pipeline cards={turn.trace} />}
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
                      {turn.running && !turn.answer && (
                        <div className="answer-card">
                          <p className="chat-running" role="status">生成中…</p>
                        </div>
                      )}
                      {turn.answer && (() => {
                        const { main, tail } = splitUnanswered(turn.answer);
                        const streaming = !turn.final
                          || (ti === turns.length - 1 && pendingChars() > 0);
                        const anchors = turn.final?.anchors;
                        const nMissing = tail ? (tail.match(/未明确说明/g) || []).length : 0;
                        return (
                        <div className="answer-card">
                          {turn.cacheNote && (
                            <p className="cache-note" data-testid="cache-note">⚡ {turn.cacheNote}</p>
                          )}
                          <MarkdownWithCitations
                            text={main}
                            anchors={anchors}
                            onEvidence={showEvidence}
                            onMemory={(mid) => showMemory(mid, turn.final?.memory_anchors)}
                            memoryAnchors={turn.final?.memory_anchors}
                            streaming={streaming} />
                          {tail && (streaming ? (
                            <MarkdownWithCitations
                              text={tail}
                              anchors={anchors}
                              onEvidence={showEvidence}
                              onMemory={(mid) => showMemory(mid, turn.final?.memory_anchors)}
                              memoryAnchors={turn.final?.memory_anchors}
                              streaming />
                          ) : (
                            <Fold title={`未能回答的部分（${nMissing} 条未明确说明）`}>
                              <MarkdownWithCitations
                                text={tail}
                                anchors={anchors}
                                onEvidence={showEvidence}
                                onMemory={(mid) => showMemory(mid, turn.final?.memory_anchors)}
                                memoryAnchors={turn.final?.memory_anchors} />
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
                          <button type="button" className="msg-act" onClick={() => void copyAnswer(turn)}
                            title="复制回答" aria-label="复制回答">
                            <Copy size={16} /><span>复制</span>
                          </button>
                          {ti === turns.length - 1 && (
                            <button type="button" className="msg-act" disabled={inFlight}
                              onClick={() => regenerate(ti)} title="重新生成" aria-label="重新生成">
                              <Refresh size={16} /><span>重新生成</span>
                            </button>
                          )}
                          {/* 右端元信息：承接的 Agent + 证据条数（原助手消息头的头像行已并入这里） */}
                          <span className="msg-meta">
                            {turn.final.agent && (
                              <span className="badge ok">{AGENT_LABEL[turn.final.agent] ?? turn.final.agent}</span>
                            )}
                            {(() => {
                              const n = Object.keys(turn.final.anchors ?? {}).filter((k) => k.startsWith("E")).length;
                              return n > 0 && <span>引用 {n} 条</span>;
                            })()}
                          </span>
                        </div>
                      )}
                      {turn.failed && turn.final?.resumable && turn.threadId && (
                        <div className="resume-bar">
                          <span className="badge warn"><AlertCircle size={12} />图执行中断 · 断点已保存</span>
                          <button type="button" className="chip clickable" disabled={inFlight}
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
                  <button type="button" className="msg-jump" aria-label="回到底部" title="回到底部"
                    onClick={() => {
                      atBottomRef.current = true;
                      setShowJump(false);
                      msgsRef.current?.scrollTo({ top: msgsRef.current.scrollHeight, behavior: "smooth" });
                    }}>
                    <ArrowDown size={18} />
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
              <span className={`chip ${lastTurn?.final && !lastTurn.running ? "ok" : inFlight ? "accent" : "gray"}`}>
                {lastTurn?.final && !lastTurn.running ? "已完成" : inFlight ? "执行中" : "待命"}
              </span>
              <span className="ev-head-spacer" />
              <button type="button" className="icon-btn sm" onClick={flipTrace} title="收起" aria-label="收起">
                <X size={16} />
              </button>
            </div>
            <div className="trace-drawer-body">
              <TracePanel tl={lastTurn?.tl ?? []} busy={inFlight} final={lastTurn?.final ?? null}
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
