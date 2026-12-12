"use client";

/**
 * 「最近对话」列表（嵌入全局侧栏上下文区块；chatglm.cn 同款规格）：
 * 时间分组（今天/昨天/7 天内/更早）+ hover 出「更多」菜单（重命名 / 删除）。
 * 外壳（字标/导航/折叠）由 AppShell 负责，本组件只渲染列表。
 * 数据源 GET /api/conversations（AppShell 拉取），跨组件协调走 window CustomEvent：
 *   meridian:conv-refresh（AppShell↔chat 互相同步列表）/ conv-deleted（删除回传）。
 */
import { useEffect, useMemo, useState } from "react";
import { More, Pencil, Trash } from "@/components/icons";
import ConfirmDialog from "@/components/ui/ConfirmDialog";

export interface ConversationItem {
  id: string;
  title: string;
  turns: number;
  last_question?: string;
  updated_at: number;
}

/** 时间分组口径与 ChatGLM 一致：今天/昨天/7 天内/更早（按日界而非 24h）。 */
function groupOf(ts: number): string {
  const d = new Date(ts * 1000);
  const now = new Date();
  const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((day(now) - day(d)) / 86400000);
  if (days <= 0) return "今天";
  if (days === 1) return "昨天";
  if (days <= 7) return "7 天内";
  return "更早";
}

export default function ChatHistoryList({ items, activeId,
  onOpen, onRename, onDelete }: {
  items: ConversationItem[];
  activeId: string;
  onOpen: (id: string) => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
}) {
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [menuId, setMenuId] = useState<string | null>(null);   // 「更多」菜单打开的会话
  const [delId, setDelId] = useState<string | null>(null);     // 待确认删除的会话

  const groups = useMemo(() => {
    const kw = q.trim().toLowerCase();
    const filtered = kw
      ? items.filter((c) => (c.title + (c.last_question ?? "")).toLowerCase().includes(kw))
      : items;
    const order = ["今天", "昨天", "7 天内", "更早"];
    const m = new Map<string, ConversationItem[]>();
    for (const c of filtered) {
      const g = groupOf(c.updated_at);
      if (!m.has(g)) m.set(g, []);
      m.get(g)!.push(c);
    }
    return order.filter((g) => m.has(g)).map((g) => [g, m.get(g)!] as const);
  }, [items, q]);

  const commitRename = (id: string) => {
    const t = draft.trim();
    setEditing(null);
    if (t) onRename(id, t);
  };

  // 「更多」菜单：Esc 关闭（此前只有遮罩，键盘用户出不去）
  useEffect(() => {
    if (!menuId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuId(null);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [menuId]);

  /** conv-item 键盘开启：Enter/Space 与点击同口径；来自内层 input/按钮的按键不劫持。 */
  const openOnKey = (e: React.KeyboardEvent, id: string) => {
    if (e.target !== e.currentTarget) return;
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    if (id !== activeId) onOpen(id);
  };

  const delTarget = delId ? items.find((c) => c.id === delId) : undefined;

  return (
    <div className="side-conv">
      <input className="conv-search" placeholder="搜索会话…" value={q} aria-label="搜索会话"
        onChange={(e) => setQ(e.target.value)} />
      <div className="conv-list">
        {groups.length === 0 && (
          <p className="conv-empty">{items.length === 0 ? "暂无历史会话" : "无匹配会话"}</p>
        )}
        {groups.map(([g, list]) => (
          <div key={g} className="conv-group">
            <span className="conv-group-label">{g}</span>
            {list.map((c) => (
              <div key={c.id}
                className={`conv-item${c.id === activeId ? " active" : ""}`}
                data-testid="conv-item"
                role={editing === c.id ? undefined : "button"}
                tabIndex={editing === c.id ? undefined : 0}
                aria-current={c.id === activeId || undefined}
                onClick={() => c.id !== activeId && onOpen(c.id)}
                onKeyDown={(e) => openOnKey(e, c.id)}>
                {editing === c.id ? (
                  <input className="conv-rename" autoFocus value={draft} aria-label="会话标题"
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      // IME 组合中的 Enter 是选字确认，不得提交重命名
                      if (e.key === "Enter" && !e.nativeEvent.isComposing) commitRename(c.id);
                      if (e.key === "Escape") setEditing(null);
                    }}
                    onBlur={() => commitRename(c.id)}
                    onClick={(e) => e.stopPropagation()} />
                ) : (
                  <span className="conv-item-title" title={c.title}>{c.title}</span>
                )}
                {editing !== c.id && (
                  <>
                    <span className="conv-turns">{c.turns}轮</span>
                    <span className="conv-item-ops">
                      <button className="conv-op" title="更多" aria-label="更多操作"
                        aria-expanded={menuId === c.id}
                        onClick={(e) => { e.stopPropagation(); setMenuId(menuId === c.id ? null : c.id); }}>
                        <More size={16} />
                      </button>
                    </span>
                  </>
                )}
                {menuId === c.id && (
                  <>
                    <div className="menu-mask" onClick={() => setMenuId(null)} aria-hidden />
                    <div className="menu end conv-menu" role="menu">
                      <button className="menu-item" role="menuitem"
                        onClick={(e) => { e.stopPropagation(); setMenuId(null); setEditing(c.id); setDraft(c.title); }}>
                        <Pencil size={16} />重命名
                      </button>
                      <button className="menu-item danger" role="menuitem"
                        onClick={(e) => { e.stopPropagation(); setMenuId(null); setDelId(c.id); }}>
                        <Trash size={16} />删除
                      </button>
                    </div>
                  </>
                )}
              </div>
            ))}
          </div>
        ))}
      </div>
      {/* 受控确认框：菜单卸载后仍需存活，故挂在列表根而非菜单内 */}
      <ConfirmDialog open={!!delId} onOpenChange={(o) => { if (!o) setDelId(null); }}
        title="删除会话"
        desc={delTarget ? `将删除「${delTarget.title}」及其全部问答记录，不可恢复。` : undefined}
        confirmLabel="删除" danger
        onConfirm={() => { if (delId) onDelete(delId); setDelId(null); }} />
    </div>
  );
}
