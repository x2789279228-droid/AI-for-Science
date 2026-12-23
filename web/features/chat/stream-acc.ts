/**
 * 对话流式状态机的纯函数层（R11 自 ChatScreen.tsx 逐字迁出）：
 * Turn 数据形状 / 分级作答切分 / 时间线追加 / 流式合帧缓冲。
 * 无 React 依赖——flush/平滑调度在 useChatStream，本文件可独立单测。
 */
import type { FinalEvent, Hit, QaTrace, TLEvent, TraceCard, TurnRecord } from "@/lib/api";

export interface Turn {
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
  running?: boolean;   // 后端仍在生成（重新进入会话时还原出的在途轮次；轮询到终态为止）
  cacheNote?: string;  // P6：cache_hit 事件文案（如「缓存答案 · 数据版本 12 · 5 小时前」）
  tl: TLEvent[];       // 协议 v1.1：有序时间线事件流（右侧 TracePanel 数据源）
}

/** 回放事件流里的**最后一个** final。失败尝试与续跑成功的轮次，账本里有两个 final
 *  （先「[执行失败…]」后成功稿）——取第一个的话，续跑成功的轮次重开会话又变回「执行失败」，
 *  并挂着点了返回 409 的续跑按钮。 */
export function lastFinal(events: { kind: string; data: Record<string, unknown> }[]):
  FinalEvent | null {
  for (let i = events.length - 1; i >= 0; i--) {
    if (events[i].kind === "final") return events[i].data as unknown as FinalEvent;
  }
  return null;
}

/** 会话历史水合：chat_threads 的轮次记录 + 回放事件流 → Turn。
 *  - 在途轮次（status=running）标 running：界面显示「生成中」并轮询到终态，而不是只剩问题；
 *  - 时间线事件（plan / tool_call / tool_result / evidence / verifier / retrieval）按发生顺序
 *    还原——此前历史轮次的 Trace 抽屉「执行」页、管线条与检索明细都是空的。 */
export function turnFromRecord(r: TurnRecord, tr: QaTrace | null, convId: string): Turn {
  const running = r.status === "running";
  const turn: Turn = {
    question: r.question, answer: running ? "" : r.answer || "", trace: [], retrieval: null,
    final: null, tl: [], thinking: "", thinkingActive: false, threadId: r.thread_id,
    failed: r.status === "failed", running,
  };
  const events = tr?.events ?? [];
  for (const e of events) {
    switch (e.kind) {
      case "trace": {
        const card = e.data as unknown as TraceCard;
        turn.trace.push(card);
        turn.tl.push({ kind: "trace", data: card });
        break;
      }
      case "plan": case "tool_call": case "tool_result": case "evidence": case "verifier":
        turn.tl.push({ kind: e.kind, data: e.data } as unknown as TLEvent);
        break;
      case "retrieval":
        turn.retrieval = e.data as unknown as { channels: string[]; hits: Hit[] };
        break;
      default:
        break;   // delta 已落在 answer；final / done / meta 另行处理
    }
  }
  // 合并记账后的思维链（回放里连续 reasoning_delta 已由后端合并）
  turn.thinking = events
    .filter((e) => e.kind === "reasoning_delta")
    .map((e) => String(e.data.text ?? "")).join("");
  if (running) return turn;
  const fin = lastFinal(events);
  if (fin) {
    turn.final = { ...fin, thread_id: r.thread_id, conversation_id: convId };
    turn.answer = fin.answer || r.answer || "";
    if (fin.trace?.length) turn.trace = fin.trace;   // 定稿自带的执行卡（跨续跑累加）
    turn.failed = r.status === "failed";             // 线程终态说了算，不看中途那版失败稿
  }
  return turn;
}

/** 分级作答折叠（v2.3.0 UI）：把「未能回答的部分」小节从正文切出，final 后折叠成
 *  chip（默认收起、点击展开）——主体回答一屏可读；流式期照常全量显示不跳变。 */
const UNANSWERED_HEAD = /(?:^|\n)\s*(?:#{1,6}\s*)?\**\s*未能回答的部分\s*\**\s*[:：]?[ \t]*(?=\n|$)/;

export function splitUnanswered(text: string): { main: string; tail: string | null } {
  const m = text.match(UNANSWERED_HEAD);
  if (!m || m.index === undefined) return { main: text, tail: null };
  return { main: text.slice(0, m.index).trimEnd(), tail: text.slice(m.index).trim() };
}

/** 时间线事件追加：ask 更新最后一轮，resume 按索引更新。 */
export function appendTL(t: Turn[], i: number, kind: TLEvent["kind"], data: TLEvent["data"]): Turn[] {
  const c = [...t];
  if (c[i]) c[i] = { ...c[i], tl: [...c[i].tl, { kind, data }] };
  return c;
}

/** 流式合帧缓冲：reasoning/delta 高密度到达时 ~50ms 批量应用，防全页重渲染风暴。 */
export interface StreamAcc {
  idx: number;
  thinking: string;      // 思考流全量（替换式）
  answer: string;        // 正文增量（追加式，应用后清零）
  applied: string;       // 已写入 turn.answer 的正文累计（final 判断「是否采用整文」用）
  thinkingActive: boolean;
  thinkStart: number | null;
  answerStart: number | null;
}

export const emptyAcc = (idx: number): StreamAcc => ({
  idx, thinking: "", answer: "", applied: "", thinkingActive: false,
  thinkStart: null, answerStart: null,
});
