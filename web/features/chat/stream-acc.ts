/**
 * 对话流式状态机的纯函数层（R11 自 ChatScreen.tsx 逐字迁出）：
 * Turn 数据形状 / 分级作答切分 / 时间线追加 / 流式合帧缓冲。
 * 无 React 依赖——flush/平滑调度在 useChatStream，本文件可独立单测。
 */
import type { FinalEvent, Hit, TLEvent, TraceCard } from "@/lib/api";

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
  tl: TLEvent[];       // 协议 v1.1：有序时间线事件流（右侧 TracePanel 数据源）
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
