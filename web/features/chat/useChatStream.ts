"use client";

/**
 * 对话流式状态机 Hook（R11 自 ChatScreen.tsx 逐字迁出）：
 * turns/busy 状态 + 流式合帧（~50ms 批量 applyAcc）+ 正文平滑渲染（rAF 自适应出队）
 * + ask（流式问答）/ resumeTurn（断点续跑，按索引原轮更新）/ stopGeneration（协作停止）。
 *
 * 行为口径与迁出前一致：
 * - UI 前置动作（清空输入框/收起范围弹层）留在调用方 onSubmit——原 ask() 开头的
 *   同步 setState 序列分两段后仍同批提交，渲染结果不变；
 * - opts 经 ref 每次渲染同步最新闭包——与原 ask 内联闭包读取 agent/docMode/
 *   thinkEnabled/selected/conversationId 的时机逐点等价；
 * - final 后不重置 accRef（idx 保持有效），平滑队列仅在 final 整文被采用时清空。
 */
import { useRef, useState } from "react";
import {
  MemoryBriefEvent, resumeChat, stopChat, streamChat,
} from "@/lib/api";
import { useIsland } from "@/lib/island";
import { isFailedFinal } from "@/components/chat/chat-shared";
import { appendTL, emptyAcc, type Turn } from "./stream-acc";

export interface ChatStreamOpts {
  selected: Set<string>;
  agent: string;
  docMode: "paper" | "general";
  thinkEnabled: boolean;
  conversationId: () => string;
  onGuardrail: (msg: string) => void;         // capHint（选文/截断提示）
  onMemoryBrief: (d: MemoryBriefEvent) => void;
  refreshConversations: () => void;
}

export function useChatStream(opts: ChatStreamOpts) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const accRef = useRef(emptyAcc(-1));
  const flushTimer = useRef<number | null>(null);
  const smoothRef = useRef<{ pending: string; raf: number | null; last: number }>(
    { pending: "", raf: null, last: 0 });
  const island = useIsland();
  // 每次渲染同步最新闭包——ask/resume 进入时读到的 selected/agent/thinkEnabled/
  // conversationId 与原内联闭包（当次渲染值）逐点等价。
  const optsRef = useRef<ChatStreamOpts>(opts);
  optsRef.current = opts;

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

  /** 流式问答（UI 前置动作——清空输入框/收起范围弹层——由调用方完成）。 */
  const ask = async (q: string) => {
    const o = optsRef.current!;
    setBusy(true);
    const t0 = performance.now();
    stopSmooth();
    accRef.current = emptyAcc(turns.length);
    const turn: Turn = { question: q, answer: "", thinking: "", thinkingActive: false,
      trace: [], retrieval: null, final: null, tl: [] };
    setTurns((t) => [...t, turn]);
    try {
      await streamChat(q, Array.from(o.selected), {
        guardrail: (d) => o.onGuardrail(String(d.message ?? "")),
        meta: (d) => setTurns((t) => {
          const c = [...t];
          const i = c.length - 1;
          if (c[i]) c[i] = { ...c[i], threadId: d.thread_id };
          return c;
        }),
        memoryBrief: (d) => o.onMemoryBrief(d),   // 模块七：开场简报实时刷新（meta 后直发）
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
      }, o.conversationId(), o.agent, o.docMode, o.thinkEnabled);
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
      o.refreshConversations();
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
      optsRef.current?.refreshConversations();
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

  /** 渲染期平滑队列存量（streaming 判定用；与原 smoothRef.current.pending 同源）。 */
  const pendingChars = () => smoothRef.current.pending.length;

  return { turns, setTurns, busy, ask, resumeTurn, stopGeneration, pendingChars };
}
