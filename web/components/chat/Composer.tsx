"use client";

/**
 * 输入框（composer，Kimi 式规格）：textarea + 工具行 + 托盘。
 * 工具行（框内右侧）：深度思考开关、发送·停止；托盘（框下）：检索范围胶囊（向上弹文献多选）、Agent 选择。
 * 纯展示组件：全部状态由 ChatScreen 持有并经 props 传入（流式机器不在本文件）。
 */
import { useEffect, useRef, useState } from "react";
import type { Paper } from "@/lib/api";
import { ChevronDown, Library, Send, Spark, Stop } from "@/components/icons";

/** P2 思考档位（UI 三档；后端另有 auto 内部分出的 low 档，不在 UI 直接暴露）。 */
export type ThinkEffort = "auto" | "off" | "deep";
const THINK_OPTIONS: { key: ThinkEffort; label: string; title: string }[] = [
  { key: "auto", label: "自动", title: "自适应思考：简单题直答，复杂题轻量思考（推荐）" },
  { key: "off", label: "关闭", title: "关闭深度思考：首字最快，不展示思维链" },
  { key: "deep", label: "深度", title: "深度思考：回答前流式展示模型思维链（较慢）" },
];

export interface ComposerProps {
  question: string;
  onQuestion: (v: string) => void;
  placeholder: string;
  busy: boolean;
  /** 暂不可输入（会话历史加载中）：禁用输入与发送，但不显示成「执行中」的停止钮。 */
  disabled?: boolean;
  /** 发送可用性：发送按钮与 Enter 同口径（此前只有按钮受 canSend 约束，Enter 不看）。 */
  canSend: boolean;
  textareaRef: React.RefObject<HTMLTextAreaElement>;
  // P2：深度思考从两态升级为四态选择器（UI 暴露 auto/关/深度三档，low 由 auto 内部分档）。
  thinkEffort: ThinkEffort;
  onThinkEffort: (v: ThinkEffort) => void;
  scopeTitle: string;
  scopeLabel: string;
  scopeOpen: boolean;
  onScopeOpen: (open: boolean) => void;
  scopeEmptyText: string;
  scopePickText: string;
  papers: Paper[];
  selected: Set<string>;
  onToggleSelected: (paperId: string, checked: boolean) => void;
  agent: string;
  onAgent: (v: string) => void;
  agentOptions: { value: string; label: string; ready: boolean; note?: string }[];
  onSend: () => void;
  onStop: () => void;
}

export default function Composer(p: ComposerProps) {
  const parsed = p.papers.filter((x) => x.parsed);
  const canSend = p.canSend && !p.busy && !p.disabled && p.question.trim().length > 0;
  const locked = p.busy || !!p.disabled;
  const scopeToggleRef = useRef<HTMLButtonElement>(null);
  const scopePopRef = useRef<HTMLDivElement>(null);
  const { scopeOpen, onScopeOpen } = p;

  // 范围弹层：Esc / 点击弹层与触发器之外关闭（此前只能再点一次触发器）
  useEffect(() => {
    if (!scopeOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onScopeOpen(false);
    };
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (scopePopRef.current?.contains(t) || scopeToggleRef.current?.contains(t)) return;
      onScopeOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [scopeOpen, onScopeOpen]);
  return (
    <div className="dock">
      <div className="dock-box">
        <textarea ref={p.textareaRef} className="dock-input" rows={1}
          value={p.question}
          aria-label="提问输入框"
          onChange={(e) => {
            p.onQuestion(e.target.value);
            e.target.style.height = "auto";
            e.target.style.height = Math.min(e.target.scrollHeight, 220) + "px";
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();   // 空输入 / 加载中：既不插入换行，也不发请求
              if (canSend) p.onSend();
            }
          }}
          placeholder={p.disabled
            ? "正在加载会话历史…"
            : p.busy ? "Agent 执行中…" : p.placeholder}
          disabled={locked}
        />
        <div className="dock-tools">
          <div className="think-seg" data-testid="think-switch" role="group"
            aria-label="思考档位">
            <Spark size={15} className="think-seg-ico" />
            {THINK_OPTIONS.map((o) => (
              <button type="button" key={o.key} className={`think-seg-btn${p.thinkEffort === o.key ? " on" : ""}`}
                data-testid={`think-${o.key}`} aria-pressed={p.thinkEffort === o.key}
                title={o.title} onClick={() => p.onThinkEffort(o.key)}>
                <span>{o.label}</span>
              </button>
            ))}
          </div>
          {p.busy ? (
            <button type="button" className="send-btn stop" data-testid="stop-btn"
              onClick={p.onStop} aria-label="停止生成" title="停止生成">
              <Stop size={20} />
            </button>
          ) : (
            <button type="button" className="send-btn" onClick={p.onSend}
              disabled={!canSend} aria-label="发送" title="发送（Enter）">
              <Send size={20} />
            </button>
          )}
        </div>
      </div>
      {/* 托盘：文献范围与 Agent 选择放在输入框下方 */}
      <div className="dock-tray">
        <button type="button" className="tray-btn" data-testid="scope-toggle" ref={scopeToggleRef}
          title={`检索范围：${p.scopeTitle}`} aria-expanded={p.scopeOpen} aria-haspopup="true"
          onClick={() => p.onScopeOpen(!p.scopeOpen)}>
          <Library size={18} />
          <span>{p.scopeLabel}</span>
          <ChevronDown size={14} />
        </button>
        <AgentDrop value={p.agent} options={p.agentOptions} onChange={p.onAgent} />
      </div>
      {p.scopeOpen && (
        <div className="menu up scope-pop" role="group" aria-label="检索范围" ref={scopePopRef}>
          <div className="menu-label">{p.scopePickText}</div>
          {parsed.map((x) => (
            <label key={x.id} className="scope-item">
              <input type="checkbox" checked={p.selected.has(x.id)}
                onChange={(e) => p.onToggleSelected(x.id, e.target.checked)} />
              <span title={x.title}>{x.title}</span>
            </label>
          ))}
          {parsed.length === 0 && <p className="kv scope-empty">{p.scopeEmptyText}</p>}
        </div>
      )}
    </div>
  );
}

/** Agent 选择下拉（托盘内，向上弹菜单）。 */
function AgentDrop({ value, options, onChange }: {
  value: string;
  options: { value: string; label: string; ready: boolean; note?: string }[];
  onChange: (v: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const sel = options.find((o) => o.value === value) ?? options[0];

  // 菜单：Esc 关闭（此前只有遮罩，键盘用户出不去）
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);
  return (
    <div className="agent-drop">
      {open && (
        <div className="menu-mask" onClick={() => setOpen(false)} aria-hidden />
      )}
      <button type="button" className="tray-btn" onClick={() => setOpen((o) => !o)}
        aria-expanded={open} aria-haspopup="menu" title="选择承接本次提问的 Agent">
        {sel.label}
        <ChevronDown size={14} />
      </button>
      {open && (
        <div className="menu up agent-drop-menu" role="menu">
          {options.map((o) => (
            <button key={o.value} type="button" role="menuitem"
              className={`menu-item${o.value === value ? " sel" : ""}`}
              onClick={() => { onChange(o.value); setOpen(false); }}>
              {o.label}
              <span className="menu-note">{o.ready ? (o.note ?? "") : "降级执行"}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
