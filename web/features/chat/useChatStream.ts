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
 *   thinkEffort/selected/conversationId 的时机逐点等价；
 * - final 后不重置 accRef（idx 保持有效），平滑队列在 final 定稿时清空。
 *
 * 2026-12 审查修复：
 * - ask(q, replaceIndex)：重新生成时「移除旧轮 + 追加新轮」在同一次更新里完成，流式缓冲
 *   的下标与实际落位一致。此前缓冲按移除前的长度建在下标 N、新轮落在 N-1，思考与正文
 *   增量全部落空，直到 final 才一次性出全文（请求中途失败则已生成的内容全丢）；
 * - final 一律采用后端整文：定稿是过了引用校验、落库与复制用的那一份。此前「final 不是
 *   流式文本的前缀就保留流式文本」——定向重生成后流式文本是首版 + 重生成版的拼接，
 *   被剔除的越界引用、裁掉的矛盾句也留在页面上；定向重生成开始时（trace 卡 pending_regen）
 *   清掉已流出的旧版；
 * - 流结束却没等到 final（后端重启 / 代理断流）→ 收起光标并标注「连接中断」，不再是
 *   永远打字中的半截回答；请求抛错同样给出定稿（错误文本 + request_failed）；
 * - 停止生成打给当前在跑的线程：续跑中间某轮时，末轮的线程不是它；
 * - 一轮结束后失效会话轮次缓存（10s TTL）：否则马上重开同一会话看不到刚完成的一轮。
 */
import { useEffect, useRef, useState } from "react";
import {
  FinalEvent, MemoryBriefEvent, resumeChat, stopChat, streamChat,
} from "@/lib/api";
import { invalidate } from "@/lib/data-cache";
import { useIsland } from "@/lib/island";
import { isFailedFinal, isTimeoutFinal } from "@/components/chat/chat-shared";
import { appendTL, emptyAcc, type Turn } from "./stream-acc";

export interface ChatStreamOpts {
  selected: Set<string>;
  agent: string;
  docMode: "paper" | "general";
  // P2：思考档位（auto/off/low/deep）。thinking 布尔由 effort!=="off" 派生（后端仍以
  // effort 为准；bool 仅保留旧字段兼容位）。
  thinkEffort: string;
  conversationId: () => string;
  onGuardrail: (msg: string) => void;         // capHint（选文/截断提示）
  onMemoryBrief: (d: MemoryBriefEvent) => void;
  refreshConversations: () => void;
}

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** 没有后端定稿时的替代 final：让光标收起、操作行出现，并把原因如实带进 guardrails。 */
const syntheticFinal = (turn: Turn, answer: string, guardrail: string): FinalEvent => ({
  answer, claims: [], mode: "none", guardrails: [guardrail],
  trace: turn.trace.length ? turn.trace : undefined, thread_id: turn.threadId,
});

export function useChatStream(opts: ChatStreamOpts) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const accRef = useRef(emptyAcc(-1));
  const flushTimer = useRef<number | null>(null);
  const smoothRef = useRef<{ pending: string; raf: number | null; last: number }>(
    { pending: "", raf: null, last: 0 });
  const activeThreadRef = useRef("");      // 当前在跑的线程（ask 的末轮 / resumeTurn 的任意轮）
  const runAcRef = useRef<AbortController | null>(null);   // 当前在跑流的 AbortController（卸载即断）
  const island = useIsland();
  // 每次渲染同步最新闭包——ask/resume 进入时读到的 selected/agent/thinkEffort/
  // conversationId 与原内联闭包（当次渲染值）逐点等价。
  const optsRef = useRef<ChatStreamOpts>(opts);
  optsRef.current = opts;

  // 卸载即断：终止在途问答流（fetch + SSE 下载）、停掉 50ms 合帧定时器与 rAF 平滑循环——
  // 否则离开页面后下载与定时器仍在后台跑，「问答完成/连接中断」等岛提示还会追到别的页面弹出。
  useEffect(() => () => {
    runAcRef.current?.abort();
    stopSmooth();
    if (flushTimer.current != null) {
      window.clearTimeout(flushTimer.current);
      flushTimer.current = null;
    }
  }, []);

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

  /** final 定稿：一律采用后端整文（见文件头）。平滑队列里尚未打出的字符已含在整文里。
   *  ti 可给下标，或给「从当前轮次数推下标」的函数（ask 的新轮恒在末尾）。 */
  const adoptFinal = (ti: number | ((t: Turn[]) => number), d: FinalEvent) => {
    flushNow();
    stopSmooth();
    setTurns((t) => {
      const c = [...t];
      const i = typeof ti === "function" ? ti(t) : ti;
      const cur = c[i];
      if (!cur) return t;
      c[i] = {
        ...cur,
        answer: d.answer || cur.answer,   // 后端定稿为空（极端裁剪）时保留已打出的正文
        thinkingActive: false,   // final 到达 → 思考必然结束（无 delta 的拒答/抽取式轮也正确收起）
        trace: d.trace?.length ? d.trace : cur.trace,
        final: d,
        threadId: d.thread_id ?? cur.threadId,
        failed: isFailedFinal(d),
        running: false,
      };
      return c;
    });
  };

  /** 后端要从头重写正文（引用校验未通过 → 定向重生成）：清掉已流出的旧版。 */
  const resetStreamed = (idx: number) => {
    stopSmooth();
    accRef.current = emptyAcc(idx);
    setTurns((t) => {
      const c = [...t];
      if (c[idx]) {
        c[idx] = { ...c[idx], answer: "", thinking: "", thinkingMs: undefined, thinkingActive: false };
      }
      return c;
    });
  };

  const emitsFinalToast = (d: FinalEvent, secs: number) => {
    if (isTimeoutFinal(d)) {
      island.emit({ key: "qa", kind: "error", title: `问答超时 · 用时 ${secs}s`,
        detail: "后端可能仍在执行，稍后重开会话查看结果" });
    } else if (isFailedFinal(d)) {
      island.emit({ key: "qa", kind: "info", title: "图执行中断", detail: "断点已保存,可从失败节点恢复" });
    } else {
      island.emit({ key: "qa", kind: "success", title: `问答完成 · 用时 ${secs}s`,
        detail: `论断 ${d.claims?.length ?? 0} 条已逐条校验` });
    }
  };

  /** 流式问答（UI 前置动作——清空输入框/收起范围弹层——由调用方完成）。
   *  replaceIndex：重新生成——移除该下标的旧轮，新轮追加在末尾（后端自然产生新 thread）。 */
  const ask = async (q: string, replaceIndex?: number) => {
    const o = optsRef.current!;
    setBusy(true);
    const t0 = performance.now();
    stopSmooth();
    // 移除旧轮与追加新轮在同一次 setTurns 里完成；缓冲下标 = 此刻的轮数（移除一轮则减一）
    accRef.current = emptyAcc(turns.length - (replaceIndex != null ? 1 : 0));
    activeThreadRef.current = "";
    const turn: Turn = { question: q, answer: "", thinking: "", thinkingActive: false,
      trace: [], retrieval: null, final: null, tl: [] };
    setTurns((t) => replaceIndex != null
      ? [...t.filter((_, i) => i !== replaceIndex), turn]
      : [...t, turn]);
    let gotFinal = false;
    const ac = new AbortController();          // 本次 run 的中断句柄：卸载时由 unmount effect 触发
    runAcRef.current = ac;
    try {
      await streamChat(q, Array.from(o.selected), {
        guardrail: (d) => o.onGuardrail(String(d.message ?? "")),
        meta: (d) => {
          activeThreadRef.current = d.thread_id;
          setTurns((t) => {
            const c = [...t];
            const i = c.length - 1;
            if (c[i]) c[i] = { ...c[i], threadId: d.thread_id };
            return c;
          });
        },
        memoryBrief: (d) => o.onMemoryBrief(d),   // 模块七：开场简报实时刷新（meta 后直发）
        cacheHit: (d) => setTurns((t) => {       // P6：命中缓存 → 标注「缓存答案（数据版本 X）」
          const c = [...t]; const i = c.length - 1;
          if (c[i]) c[i] = { ...c[i],
            cacheNote: `缓存答案 · 数据版本 ${d.data_revision ?? "?"}`
              + (d.age_s != null ? ` · ${d.age_s}s 前` : "") };
          return c;
        }),
        trace: (card) => {
          if ((card.payload as { mode?: string } | undefined)?.mode === "pending_regen") {
            resetStreamed(accRef.current.idx);
          }
          setTurns((t) => {
            const c = [...t];
            const i = c.length - 1;
            c[i] = { ...c[i], trace: [...c[i].trace, card] };
            return appendTL(c, i, "trace", card);
          });
        },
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
          gotFinal = true;
          emitsFinalToast(d, Math.round((performance.now() - t0) / 1000));
          adoptFinal((t) => t.length - 1, d);
        },
      }, o.conversationId(), o.agent, o.docMode,
        o.thinkEffort !== "off", ac.signal, o.thinkEffort);
      if (!gotFinal) {   // 流以 EOF 结束却没有 final：后端重启 / 代理断流
        flushNow();
        setTurns((t) => {
          const c = [...t];
          const i = c.length - 1;
          const cur = c[i];
          if (!cur) return t;
          const answer = cur.answer.trim() || "（连接中断，本次未产出内容。）";
          c[i] = { ...cur, answer, thinkingActive: false, running: false,
            final: syntheticFinal(cur, answer, "stream_interrupted") };
          return c;
        });
        island.emit({ key: "qa", kind: "error", title: "连接中断",
          detail: "回答可能不完整，可点「重新生成」重试" });
      }
    } catch (e) {
      if (ac.signal.aborted) return;   // 卸载中断：组件已不在，不定稿、不弹提示
      flushNow();
      const msg = errText(e);
      island.emit({ key: "qa", kind: "error", title: "问答请求失败", detail: msg });
      setTurns((t) => {
        const c = [...t];
        const i = c.length - 1;
        const cur = c[i];
        if (!cur) return t;
        const answer = `${cur.answer}\n[请求失败：${msg}]`;
        c[i] = { ...cur, answer, thinkingActive: false, running: false,
          final: syntheticFinal(cur, answer, "request_failed") };
        return c;
      });
    } finally {
      if (runAcRef.current === ac) runAcRef.current = null;
      accRef.current.thinkingActive = false;   // 流已结束：finally 的 flush 不得把 final 收起的思考态再打回 true
      flushNow();
      // 注意：不重置 accRef——final 后 idx 仍需保持有效（下次 ask/resume 启动时才重建）
      setBusy(false);
      activeThreadRef.current = "";
      invalidate("api/conversations");        // 刚完成的一轮要能立刻在重开会话时看到
      o.refreshConversations();
      window.dispatchEvent(new CustomEvent("meridian:conv-refresh"));   // 全局侧栏「最近对话」同步
    }
  };

  /** 继续执行：从最近 checkpoint 恢复失败线程，按索引更新原 Turn（不追加）。 */
  const resumeTurn = async (ti: number) => {
    const turn = turns[ti];
    if (!turn?.threadId || busy) return;
    setBusy(true);
    activeThreadRef.current = turn.threadId;
    stopSmooth();
    accRef.current = emptyAcc(ti);
    setTurns((t) => {   // 先清空该轮，防恢复重放 delta 造成文本串接
      const c = [...t];
      c[ti] = { ...c[ti], answer: "", thinking: "", thinkingActive: false, thinkingMs: undefined,
        trace: [], retrieval: null, final: null, tl: [] };
      return c;
    });
    let gotFinal = false;
    const ac = new AbortController();
    runAcRef.current = ac;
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
          gotFinal = true;
          emitsFinalToast(d, 0);
          adoptFinal(ti, d);
        },
      }, ac.signal);
      if (!gotFinal) {
        flushNow();
        setTurns((t) => {
          const c = [...t];
          const cur = c[ti];
          if (!cur) return t;
          const answer = cur.answer.trim() || "（连接中断，本次未产出内容。）";
          c[ti] = { ...cur, answer, thinkingActive: false, running: false,
            final: syntheticFinal(cur, answer, "stream_interrupted") };
          return c;
        });
        island.emit({ key: "qa", kind: "error", title: "连接中断", detail: "续跑的流被断开，可再次点「继续执行」" });
      }
    } catch (e) {
      if (ac.signal.aborted) return;   // 卸载中断：组件已不在，不定稿、不弹提示
      flushNow();
      const msg = errText(e);
      setTurns((t) => {
        const c = [...t];
        const cur = c[ti];
        if (!cur) return t;
        const answer = `${cur.answer}\n[恢复请求失败：${msg}]`;
        c[ti] = { ...cur, answer, thinkingActive: false, running: false,
          final: syntheticFinal(cur, answer, "request_failed") };
        return c;
      });
    } finally {
      if (runAcRef.current === ac) runAcRef.current = null;
      accRef.current.thinkingActive = false;
      flushNow();
      setBusy(false);
      activeThreadRef.current = "";
      invalidate("api/conversations");
      optsRef.current?.refreshConversations();
    }
  };

  /** 停止生成（ChatGLM ■）：后端协作中断 → responder 以已生成部分收尾（guardrail=user_stopped），
   * final/done 正常到达，流自然结束——无需前端断连，已显示内容照常完成逐论断校验。
   * 打给当前在跑的线程（meta 先行下发的 thread_id；续跑时是该轮自己的线程）。 */
  const stopGeneration = () => {
    const tid = activeThreadRef.current || turns[turns.length - 1]?.threadId;
    if (!tid) return;
    stopChat(tid).catch(() => {
      island.emit({ key: "qa", kind: "error", title: "停止失败", detail: "线程不存在或已结束" });
    });
  };

  /** 渲染期平滑队列存量（streaming 判定用；与原 smoothRef.current.pending 同源）。 */
  const pendingChars = () => smoothRef.current.pending.length;

  return { turns, setTurns, busy, ask, resumeTurn, stopGeneration, pendingChars };
}
