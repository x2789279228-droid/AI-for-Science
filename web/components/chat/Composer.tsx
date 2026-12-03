"use client";

/**
 * 输入框（composer，chatglm.cn 同款规格）：textarea + 工具行。
 * 工具行左：检索范围胶囊（向上弹文献多选）/ 深度思考开关；右：Agent 选择 / 发送·停止。
 * 纯展示组件：全部状态由 ChatScreen 持有并经 props 传入（流式机器不在本文件）。
 */
import { useState } from "react";
import type { Paper } from "@/lib/api";
import { ChevronDown, List, Send, Spark, Stop } from "@/components/icons";

export interface ComposerProps {
  question: string;
  onQuestion: (v: string) => void;
  placeholder: string;
  busy: boolean;
  canSend: boolean;
  textareaRef: React.RefObject<HTMLTextAreaElement>;
  thinkEnabled: boolean;
  onFlipThink: () => void;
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
  return (
    <div className="dock">
      <textarea ref={p.textareaRef} className="dock-input" rows={1}
        value={p.question}
        onChange={(e) => {
          p.onQuestion(e.target.value);
          e.target.style.height = "auto";
          e.target.style.height = Math.min(e.target.scrollHeight, 220) + "px";
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            p.onSend();
          }
        }}
        placeholder={p.busy ? "Agent 执行中…" : p.placeholder}
        disabled={p.busy}
      />
      <div className="dock-tools">
        <button type="button" className="pill-btn" data-testid="scope-toggle"
          title={`检索范围：${p.scopeTitle}`} aria-expanded={p.scopeOpen}
          onClick={() => p.onScopeOpen(!p.scopeOpen)}>
          <List size={16} />
          <span>{p.scopeLabel}</span>
          <ChevronDown size={14} className="pill-sub" />
        </button>
        <button type="button" className={`pill-btn${p.thinkEnabled ? " on" : ""}`}
          data-testid="think-switch" aria-pressed={p.thinkEnabled}
          title="深度思考：回答前先流式展示模型思维链（可随时开关，仅本轮生效）"
          onClick={p.onFlipThink}>
          <Spark size={16} />
          <span>深度思考</span>
        </button>
        <span className="dock-tools-spacer" />
        <AgentDrop value={p.agent} options={p.agentOptions} onChange={p.onAgent} />
        {p.busy ? (
          <button type="button" className="send-btn stop" data-testid="stop-btn"
            onClick={p.onStop} aria-label="停止生成" title="停止生成">
            <Stop size={12} />
          </button>
        ) : (
          <button type="button" className="send-btn" onClick={p.onSend}
            disabled={!p.canSend} aria-label="发送" title="发送（Enter）">
            <Send size={16} />
          </button>
        )}
      </div>
      {p.scopeOpen && (
        <div className="menu up scope-pop" role="group" aria-label="检索范围">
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

/** Agent 选择下拉（工具行右端，向上弹菜单；chatglm.cn「模型选择」同款位）。 */
function AgentDrop({ value, options, onChange }: {
  value: string;
  options: { value: string; label: string; ready: boolean; note?: string }[];
  onChange: (v: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const sel = options.find((o) => o.value === value) ?? options[0];
  return (
    <div className="agent-drop">
      {open && (
        <div className="menu-mask" onClick={() => setOpen(false)} aria-hidden />
      )}
      <button type="button" className="pill-btn" onClick={() => setOpen((o) => !o)}
        aria-expanded={open} aria-haspopup="menu" title="选择承接本次提问的 Agent">
        {sel.label}
        <ChevronDown size={16} className="pill-sub" />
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
