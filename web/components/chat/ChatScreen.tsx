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
  Anchor, ChartSpec, ConversationInfo, FinalEvent, MemoryAnchor, MemoryBriefEvent, Paper,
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
  MemoryLocModal, OutlineView, Pipeline, hasBriefContent, type EvidenceLoc,
} from "@/components/chat/AnswerParts";
import { AGENT_LABEL, AGENT_OPTIONS, isFailedFinal, secName } from "@/components/chat/chat-shared";
import { splitUnanswered, type Turn } from "@/features/chat/stream-acc";
import { useChatStream } from "@/features/chat/useChatStream";

const THINK_KEY = "meridian_think_enabled";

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
  const [thinkEnabled, setThinkEnabled] = useState(true);
  const island = useIsland();
  const { docMode, setDocMode } = useShell();
  const isGeneral = docMode === "general";
  const docModeParam = isGeneral ? "general" as const : "paper" as const;
  const msgsRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);

  const refreshConversations = () => {
    listConversations(50, true, docModeParam).then(setConversations)
      .catch(() => { /* 后端未起时静默 */ });
  };

  /** 会话标识：当前模式的会话，无则生成并持久化（「新对话」首次提问时落库）。 */
  const conversationId = () => {
    if (activeConvId) return activeConvId;
    const id = uuid();   // 非 secure 上下文（HTTP 部署）下 crypto.randomUUID 不存在
    setActiveConvId(id);
    localStorage.setItem(convKeyFor(docModeParam), id);
    return id;
  };

  // ---- 流式状态机（合帧/平滑/ask/resume/停止）：R11 外迁 features/chat/useChatStream ----
  const { turns, setTurns, busy, ask, resumeTurn, stopGeneration, pendingChars } =
    useChatStream({
      selected, agent, docMode: docModeParam, thinkEnabled,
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

  /** 发问入口：UI 前置动作（清空输入框/重置高度/收起范围弹层）后交状态机。
   *  原内联 ask() 开头的同步段——两侧 setState 同批提交，渲染时序不变。 */
  const onSubmit = (override?: string) => {
    const q = (typeof override === "string" ? override : question).trim();
    if (!q || busy) return;
    setQuestion("");
    if (taRef.current) taRef.current.style.height = "auto";
    setShowScope(false);
    void ask(q);
  };

  const flipThink = () => {
    setThinkEnabled((v) => {
      localStorage.setItem(THINK_KEY, v ? "0" : "1");
      return !v;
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
    void onSubmit(q);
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
      onSend={() => onSubmit()} onStop={stopGeneration}
    />
  );

  const home = turns.length === 0;   // 空态：问候语 + 居中输入框 + 建议问法
  const hasBrief = hasBriefContent(memBrief);   // 研究简报卡是否渲染（决定首页问候区定位方式）（lastTurn 见上）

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
                    {/* 月面字标：视觉字面是 Merıd·an（Newsreader 斜体），读屏与文本里保留 Meridian */}
                    <h1 className="chat-hero-brand">
                      <HeroMoon />
                      <span className="sr-only">Meridian</span>
                      <Wordmark />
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
                {turns.map((turn, ti) => (
                  <div key={ti} className="turn">
                    <div className="msg user"><div className="msg-bubble">{turn.question}</div></div>
                    <div className="msg bot">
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
                          || (ti === turns.length - 1 && pendingChars() > 0);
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
                          <button type="button" className="msg-act" onClick={() => void copyAnswer(turn)}
                            title="复制回答" aria-label="复制回答">
                            <Copy size={16} /><span>复制</span>
                          </button>
                          {ti === turns.length - 1 && (
                            <button type="button" className="msg-act" disabled={busy}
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
