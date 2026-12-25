"use client";

/** V6 可验证写作（O1）：提纲生成 → 用户确认 → 分节起草 / 断点续跑 → 导出 MD。
 *
 * 流程：
 * 1. planWriting(idea, paperIds) → POST /api/copilot/writing/plan → draft_id + 每节子问题/证据数；
 * 2. 用户点「确认提纲并起草」→ streamWritingDraft(draftId)（SSE status → final）；
 *    「续跑」→ streamWritingDraft(draftId, { resume: true })（已完成节字节不变，只补未完成节）；
 * 3. 每节显示状态（done / 证据不足 / LLM 不可用）与覆盖（claims_n / supported_n / unsupported_n）；
 * 4. 导出导出 content_md（既有导出逻辑同款：MD/HTML）。
 *
 * 纯逻辑 hook：不发真实网络以外的副作用；测试以 mock 驱动。 */
import { useState } from "react";
import {
  WritingDraftOut, WritingDraftSection, WritingPlanOut,
  planWriting, streamWritingDraft,
} from "@/lib/api";

export type { WritingDraftOut, WritingDraftSection, WritingPlanOut };

export interface WritingV6State {
  idea: string; setIdea: (v: string) => void;
  picked: string[]; setPicked: React.Dispatch<React.SetStateAction<string[]>>;
  plan: WritingPlanOut | null;
  draft: WritingDraftOut | null;
  busy: boolean;
  note: string;
  planWriting: () => Promise<void>;
  confirmAndDraft: () => Promise<void>;
  resumeDraft: () => Promise<void>;
  exportMd: (fmt: "md" | "html") => void;
  reset: () => void;
}

function sectionStatus(s: WritingDraftSection): "done" | "no_evidence" | "llm_off" | "pending" {
  if (s.status === "no_evidence") return "no_evidence";
  if (s.status === "llm_off") return "llm_off";
  if (s.title === "References") return "done";
  return s.status === "done" || s.content ? "done" : "pending";
}

export function sectionBadge(s: WritingDraftSection): {
  label: string; tone: "ok" | "warn" | "muted"; tip: string;
} {
  switch (sectionStatus(s)) {
    case "no_evidence":
      return { label: "证据不足", tone: "warn", tip: "库内相关证据 < 3 条，宁缺毋滥" };
    case "llm_off":
      return { label: "LLM 不可用", tone: "muted", tip: "证据已就绪，LLM 不可用时正文待生成" };
    case "pending":
      return { label: "待起草", tone: "muted", tip: "尚未起草" };
    default:
      return { label: "已校验", tone: "ok", tip: "已经 V1 总线校验（抽取论断 + 判卷）" };
  }
}

/** 每节覆盖摘要文案：「支持 3 / 未支持 1（共 4 条论断）」；无 coverage 返回 null。 */
export function coverageLine(s: WritingDraftSection): string | null {
  const c = s.coverage;
  if (!c) return null;
  return `支持 ${c.supported_n} / 未支持 ${c.unsupported_n}`
    + (c.needs_check_n ? ` / 待核对 ${c.needs_check_n}` : "")
    + `（共 ${c.claims_n} 条论断）`;
}

export function useWritingV6(): WritingV6State {
  const [idea, setIdea] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [plan, setPlan] = useState<WritingPlanOut | null>(null);
  const [draft, setDraft] = useState<WritingDraftOut | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");

  const reset = () => {
    setPlan(null);
    setDraft(null);
    setNote("");
  };

  const runPlan = async () => {
    if (!idea.trim() || !picked.length || busy) return;
    setBusy(true);
    setDraft(null);
    setNote("生成提纲与证据池…");
    try {
      const out = await planWriting(idea.trim(), picked);
      setPlan(out);
      const n = out.sections?.length ?? 0;
      setNote(`提纲已生成（${n} 节）——确认后开始起草`);
    } catch (e) {
      setNote(`提纲失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const runDraft = async (resume: boolean) => {
    if (!plan?.draft_id || busy) return;
    setBusy(true);
    setNote(resume ? "续跑：补未完成节（已完成节字节不变）…" : "起草中（每节完成即落库）…");
    let terminal = false;
    try {
      await streamWritingDraft(plan.draft_id, { resume }, {
        status: (d) => setNote(d.note || "起草中…"),
        final: (d) => {
          terminal = true;
          setDraft(d);
          const n = (d.sections ?? []).filter((s) => s.title !== "References").length;
          setNote(`完成：${n} 节 · 守卫 ${d.guardrails?.length ?? 0} 条`);
          setBusy(false);
        },
        error: (d) => {
          terminal = true;
          setNote(`出错：${d.message}`);
          setBusy(false);
        },
      });
      if (!terminal) setNote("出错：连接中断，写作流未返回终态（可续跑）");
    } catch (e) {
      setNote(`请求失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const exportMd = (fmt: "md" | "html") => {
    if (!draft?.content_md) return;
    const content = fmt === "md" ? draft.content_md
      : `<!doctype html><meta charset="utf-8"><body style="font-family:sans-serif;max-width:820px;margin:auto;line-height:1.8"><pre style="white-space:pre-wrap">${draft.content_md.replace(/</g, "&lt;")}</pre></body>`;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([content], { type: `text/${fmt};charset=utf-8` }));
    a.download = `draft.${fmt}`;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
  };

  return {
    idea, setIdea, picked, setPicked, plan, draft, busy, note,
    planWriting: runPlan,
    confirmAndDraft: () => runDraft(false),
    resumeDraft: () => runDraft(true),
    exportMd, reset,
  };
}
