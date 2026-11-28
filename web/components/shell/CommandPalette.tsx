"use client";

/**
 * ⌘K 星门（子午星图 P0-lite）：键盘优先的命令面板——页面跳转 + 文献直达。
 * - 数据懒加载：首次打开才拉 papers（listPapers）；会话不入面板（Chat 侧栏已承担）
 * - 键盘：↑/↓ 选择 · Enter 跳转 · Esc 关闭；⌘K/Ctrl+K 由 AppShell 负责开合
 * - 无后端变更、无 e2e 锚点依赖（关闭态不渲染任何元素）
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { motion, AnimatePresence } from "framer-motion";
import { listPapers, Paper } from "@/lib/api";

interface CmdkItem { href: string; label: string; group: string; meta?: string }

export default function CommandPalette({ open, pages, onClose }: {
  open: boolean;
  pages: { href: string; label: string }[];
  onClose: () => void;
}) {
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [papers, setPapers] = useState<Paper[] | null>(null);
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  // 打开时懒加载文献与聚焦；关闭即清查询（下次打开是干净的）
  useEffect(() => {
    if (!open) { setQuery(""); setActive(0); return; }
    inputRef.current?.focus();
    if (papers === null) {
      listPapers().then((ps) => setPapers(ps)).catch(() => setPapers([]));
    }
  }, [open, papers]);

  const items = useMemo<CmdkItem[]>(() => {
    const q = query.trim().toLowerCase();
    const pageItems: CmdkItem[] = pages.map((p) => ({ ...p, group: "页面" }));
    const paperItems: CmdkItem[] = (papers ?? []).map((p) => ({
      href: `/reader/${p.id}`, label: p.title || "(解析中…)", group: "文献",
      meta: p.page_count ? `${p.page_count} 页` : undefined,
    }));
    const all = [...pageItems, ...paperItems];
    if (!q) return all;
    return all.filter((it) => `${it.label} ${it.href}`.toLowerCase().includes(q));
  }, [pages, papers, query]);

  // 查询变化/列表变化 → 选中回到首位；选中项滚入可视区
  useEffect(() => { setActive(0); }, [query, papers]);
  useEffect(() => {
    listRef.current?.querySelector(".cmdk-item.on")
      ?.scrollIntoView({ block: "nearest" });
  }, [active, items.length]);

  const go = (it: CmdkItem) => { onClose(); router.push(it.href); };

  const onInputKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, items.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
    else if (e.key === "Enter") {
      e.preventDefault();
      const it = items[active];
      if (it) go(it);
    } else if (e.key === "Escape") { e.preventDefault(); onClose(); }
  };

  let lastGroup = "";
  return (
    <AnimatePresence>
      {open && (
        <motion.div className="cmdk-overlay"
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          onClick={onClose}>
          <motion.div className="cmdk" role="dialog" aria-label="命令面板"
            initial={{ opacity: 0, y: -10, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8, scale: 0.98 }}
            transition={{ type: "spring", stiffness: 380, damping: 32 }}
            onClick={(e) => e.stopPropagation()}>
            <input ref={inputRef} className="cmdk-input"
              placeholder="跳到页面、打开文献…"
              value={query} onChange={(e) => setQuery(e.target.value)}
              onKeyDown={onInputKey}
              aria-label="搜索页面或文献" />
            <div className="cmdk-list" ref={listRef}>
              {items.length === 0 && (
                <p className="cmdk-group">没有匹配项——试试标题里的关键词。</p>
              )}
              {items.map((it, i) => {
                const head = it.group !== lastGroup ? it.group : null;
                lastGroup = it.group;
                return (
                  <div key={`${it.group}:${it.href}:${i}`}>
                    {head && <div className="cmdk-group">{head}</div>}
                    <button type="button"
                      className={`cmdk-item${i === active ? " on" : ""}`}
                      onMouseEnter={() => setActive(i)}
                      onClick={() => go(it)}>
                      <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{it.label}</span>
                      {it.meta && <span className="kv num">{it.meta}</span>}
                    </button>
                  </div>
                );
              })}
            </div>
            <div className="cmdk-hint">
              <span>↑↓ 选择</span><span>Enter 打开</span><span>Esc 关闭</span>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
