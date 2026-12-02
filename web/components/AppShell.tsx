"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  Health, Paper, convKeyFor, deleteConversation, fetchHealth, listConversations, listPapers,
  renameConversation,
} from "@/lib/api";
import { IslandProvider, useIsland } from "@/lib/island";
import { ShellProvider, useShell } from "./ShellContext";
import ChatHistoryList, { ConversationItem } from "./chat/ChatHistoryList";
import {
  Activity, Chat, Compass, Eye, Graph, Judge, Library, LogoMark, PanelLeft, Pen, Plus, Reader,
} from "./icons";

/** 跨组件会话协调事件（window CustomEvent，静默无 toast）：
 *  conv-new（侧栏→chat：新建）/ conv-open（侧栏→chat：打开指定会话）
 *  conv-refresh（chat↔侧栏：列表已变，双方重拉）/ conv-deleted（侧栏→chat：删除回传） */

interface NavItem {
  href: string;
  label: string;
  Icon: (p: { size?: number; className?: string }) => React.JSX.Element;
  /** 双模式可见性：缺省=仅专业模式（学术专属页）；"both"=两模式都显示 */
  modes?: "both";
}

/** v3 主导航（Kimi 式）：前 5 项常驻，其余收进「更多」折叠组 */
const NAV_PRIMARY: NavItem[] = [
  { href: "/", label: "对话", Icon: Chat, modes: "both" },
  { href: "/library", label: "文献库", Icon: Library, modes: "both" },
  { href: "/reader", label: "阅读器", Icon: Reader, modes: "both" },
  { href: "/graph", label: "引用图谱", Icon: Graph },
  { href: "/discover", label: "检索发现", Icon: Compass },
];
const NAV_MORE: NavItem[] = [
  { href: "/copilot", label: "写作 Copilot", Icon: Pen },
  { href: "/ideas", label: "研究缝隙", Icon: Graph },
  { href: "/memory", label: "记忆", Icon: Graph },
  { href: "/health", label: "健康中心", Icon: Activity },
  { href: "/audit", label: "透明度中心", Icon: Eye },
  { href: "/judge", label: "评审导览", Icon: Judge },
];

/** 普通模式可见的导航集合（学术专属页全部隐藏；详情路由按前缀匹配） */
const GENERAL_NAV_HREFS = new Set(
  [...NAV_PRIMARY, ...NAV_MORE].filter((n) => n.modes === "both").map((n) => n.href));

function navActive(href: string, pathname: string): boolean {
  if (href === "/") return pathname === "/";
  if (href === "/reader") return pathname.startsWith("/reader");
  return pathname === href || pathname.startsWith(href + "/");
}

function relTime(ts: number): string {
  const s = Date.now() / 1000 - ts;
  if (s < 90) return "刚刚";
  if (s < 3600) return `${Math.round(s / 60)}分钟前`;
  if (s < 86400) return `${Math.round(s / 3600)}小时前`;
  return `${Math.round(s / 86400)}天前`;
}

/** 组合根:Shell(沉浸/折叠信号) + Island(全局事件)。v3：品牌动画/动态岛/外观面板下线 */
export default function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <ShellProvider>
      <IslandProvider>
        <ShellFrame>{children}</ShellFrame>
      </IslandProvider>
    </ShellProvider>
  );
}

function ShellFrame({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { immersive, setImmersive, collapsed, toggleCollapsed, docMode, setDocMode } = useShell();
  const isGeneral = docMode === "general";
  const isChatHome = pathname === "/";
  const [papers, setPapers] = useState<Paper[]>([]);
  const [health, setHealth] = useState<Health | null>(null);
  const island = useIsland();
  const llmPrev = useRef<boolean | null>(null);
  const [refsCount, setRefsCount] = useState<number | null>(null);
  const [conversations, setConversations] = useState<ConversationItem[]>([]);
  const [activeConv, setActiveConv] = useState("");
  const [moreOpen, setMoreOpen] = useState(false);   // 「更多」折叠组（localStorage 持久化）

  // 「更多」组开合记忆
  useEffect(() => {
    try { setMoreOpen(localStorage.getItem("meridian:nav-more") === "1"); } catch { /* 忽略 */ }
  }, []);
  const toggleMore = useCallback(() => {
    setMoreOpen((v) => {
      const nv = !v;
      try { localStorage.setItem("meridian:nav-more", nv ? "1" : "0"); } catch { /* 忽略 */ }
      return nv;
    });
  }, []);

  // 数据规模行 refs 数:图谱页统计写入 sessionStorage,侧栏读缓存(零额外请求)
  useEffect(() => {
    try {
      const v = sessionStorage.getItem("meridian:stats.refs");
      if (v) setRefsCount(Number(v));
    } catch { /* 忽略 */ }
  }, []);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        // 双模式：侧栏文献树/统计只展示当前模式的文档（general ↔ doc_type=general）
        const [ps, h] = await Promise.all([
          listPapers(false, isGeneral ? "general" : "paper"), fetchHealth(),
        ]);
        if (alive) { setPapers(ps); setHealth(h); }
      } catch { /* 后端未起时侧边栏静默降级 */ }
    };
    load();
    const t = setInterval(load, 6000);
    return () => { alive = false; clearInterval(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isGeneral]);

  // 最近对话：按模式过滤（专业/普通各自的历史）；conv-refresh 事件同步（chat 页广播）
  const convMode: "paper" | "general" = isGeneral ? "general" : "paper";
  const refreshConvs = useCallback(() => {
    listConversations(50, true, convMode).then(setConversations).catch(() => { /* 静默 */ });
  }, [convMode]);

  useEffect(() => {
    refreshConvs();
    setActiveConv(localStorage.getItem(convKeyFor(convMode)) ?? "");
    const onRefresh = () => {
      refreshConvs();
      setActiveConv(localStorage.getItem(convKeyFor(convMode)) ?? "");
    };
    window.addEventListener("meridian:conv-refresh", onRefresh);
    return () => window.removeEventListener("meridian:conv-refresh", onRefresh);
  }, [refreshConvs, convMode]);

  // 窄屏一次性自动折叠（不监听 resize 防拉扯）
  useEffect(() => {
    if (window.innerWidth < 1024 && !collapsed) toggleCollapsed();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 切到普通模式时若停在学术专属页 → 回首页对话（导航已隐藏，防滞留）。
  // 详情路由（如 /reader/[id]）按前缀匹配，不误伤普通模式内的子页面。
  useEffect(() => {
    if (!isGeneral) return;
    const visible = GENERAL_NAV_HREFS.has(pathname)
      || Array.from(GENERAL_NAV_HREFS).some((h) => h !== "/" && pathname.startsWith(h + "/"));
    if (!visible) router.replace("/");
  }, [isGeneral, pathname, router]);

  // LLM 可用性翻转 → 岛事件 ping(每会话只在状态变化时提示)
  useEffect(() => {
    const avail = health?.llm.available;
    if (avail === undefined) return;
    if (llmPrev.current !== null && llmPrev.current !== avail) {
      island.emit(avail
        ? { key: "llm", kind: "info", title: `LLM 已就绪(${health?.llm.model ?? ""})` }
        : { key: "llm", kind: "info", title: "LLM 不可用 · 已降级为抽取式证据模式" });
    }
    llmPrev.current = avail;
  }, [health, island]);

  // ---- 会话操作（侧栏上下文区块） ----

  const openConv = (id: string) => {
    localStorage.setItem(convKeyFor(convMode), id);
    setActiveConv(id);
    window.dispatchEvent(new CustomEvent("meridian:conv-open", { detail: { id } }));
    if (!isChatHome) router.push("/");
  };

  const newChat = useCallback(() => {
    localStorage.removeItem(convKeyFor(convMode));
    setActiveConv("");
    window.dispatchEvent(new CustomEvent("meridian:conv-new"));
    if (!isChatHome) router.push("/");
  }, [convMode, isChatHome, router]);

  const renameConv = (id: string, title: string) => {
    renameConversation(id, title)
      .then(() => window.dispatchEvent(new CustomEvent("meridian:conv-refresh")))
      .catch(() => island.emit({ key: "qa", kind: "error", title: "重命名失败" }));
  };

  const deleteConv = (id: string) => {
    deleteConversation(id)
      .then(() => {
        window.dispatchEvent(new CustomEvent("meridian:conv-refresh"));
        window.dispatchEvent(new CustomEvent("meridian:conv-deleted", { detail: { id } }));
        if (id === activeConv) {
          localStorage.removeItem(convKeyFor(convMode));
          setActiveConv("");
        }
      })
      .catch(() => island.emit({ key: "qa", kind: "error", title: "删除会话失败" }));
  };

  // 快捷键：Ctrl/⌘+K 新建对话；[ 折叠侧边栏（输入控件聚焦时不拦截）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && (e.key === "k" || e.key === "K")) {
        e.preventDefault();
        newChat();
        return;
      }
      const t = e.target as HTMLElement | null;
      const inInput = !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA"
        || t.tagName === "SELECT" || t.isContentEditable);
      if (inInput) return;
      if (e.key === "[") { e.preventDefault(); toggleCollapsed(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [newChat, toggleCollapsed]);

  const navItems = (items: NavItem[], offsetBase = 0) =>
    items.filter((n) => !isGeneral || n.modes === "both").map(({ href, label, Icon }, i) => (
      <Link key={href} href={href}
        title={collapsed ? label : undefined}
        className={`side-item ${navActive(href, pathname) ? "active" : ""}`}
        style={{ ["--i" as string]: offsetBase + i }}>
        <Icon size={16} />
        {!collapsed && <span>{label}</span>}
      </Link>
    ));

  return (
    <div className={`app${immersive ? " immersive" : ""}${collapsed ? " nav-collapsed" : ""}`}>
      <aside className="sidebar">
        {/* 1. 品牌行 */}
        <div className="side-brand">
          <span className="brand-mark"><LogoMark size={22} /></span>
          {!collapsed && <span className="brand-name">Meridian</span>}
          {!collapsed && <span style={{ flex: 1 }} />}
          <button className="mini-btn" onClick={toggleCollapsed}
            title={collapsed ? "展开侧边栏（[）" : "折叠侧边栏（[）"}
            style={{ width: 24, height: 24, padding: 0, display: "inline-flex",
              alignItems: "center", justifyContent: "center", borderRadius: 8 }}>
            <PanelLeft size={13} />
          </button>
        </div>

        {/* 2. 新对话（Kimi 式主按钮 + Ctrl K 提示；就地新建或跳首页） */}
        <a className="side-cta" title="新建对话（Ctrl K）" data-testid="new-chat"
          onClick={(e) => { e.preventDefault(); newChat(); }}>
          <Plus size={16} /> {!collapsed && "新建对话"}
          {!collapsed && <span className="kbd-hint">Ctrl K</span>}
        </a>

        {/* 3. 主导航（5 项） */}
        <div className="side-group" style={{ marginTop: 0 }}>
          {navItems(NAV_PRIMARY)}
        </div>

        {/* 3b. 更多折叠组（学术专属模块收拢于此，普通模式整组隐藏） */}
        {!isGeneral && !collapsed && (
          <div className="side-group">
            <button className="side-item side-more" onClick={toggleMore}
              aria-expanded={moreOpen} title="更多模块">
              <span className={`more-caret${moreOpen ? " open" : ""}`} aria-hidden>▾</span>
              <span>更多</span>
            </button>
            {moreOpen && <div className="side-more-group">{navItems(NAV_MORE, NAV_PRIMARY.length)}</div>}
          </div>
        )}
        {!isGeneral && collapsed && (
          <div className="side-group">{navItems(NAV_MORE, NAV_PRIMARY.length)}</div>
        )}

        {/* 4. 模式切换 */}
        {!collapsed && (
          <div className="side-group" style={{ marginTop: "auto" }}>
            <div className="seg mode-switch" data-testid="mode-switch"
              style={{ display: "flex", width: "100%", margin: "4px 0 10px" }}>
              <button className={!isGeneral ? "on" : ""} style={{ flex: 1 }}
                data-testid="mode-scholar"
                onClick={() => setDocMode("scholar")}
                title="专业模式：学术论文全功能（图谱/发现/写作/治理）">
                <Reader size={12} style={{ verticalAlign: -2, marginRight: 4 }} />专业模式
              </button>
              <button className={isGeneral ? "on" : ""} style={{ flex: 1 }}
                data-testid="mode-general"
                onClick={() => setDocMode("general")}
                title="普通模式：任意 PDF 文档的阅读与问答（教材/报告/合同）">
                <Library size={12} style={{ verticalAlign: -2, marginRight: 4 }} />普通模式
              </button>
            </div>
          </div>
        )}
        {collapsed && (
          <div style={{ display: "flex", justifyContent: "center", padding: "0 0 10px" }}>
            <button className="mini-btn" data-testid="mode-switch"
              title={isGeneral ? "切换到专业模式" : "切换到普通模式"}
              onClick={() => setDocMode(isGeneral ? "scholar" : "general")}
              style={{ width: 24, height: 24, padding: 0, display: "inline-flex",
                alignItems: "center", justifyContent: "center", borderRadius: 8 }}>
              <Reader size={13} />
            </button>
          </div>
        )}

        {/* 5. 上下文区块：首页对话 → 最近对话；其他页 → 文献树 */}
        {!collapsed && isChatHome && (
          <>
            <span className="side-sec-label">
              最近对话 <em className="sec-count">{conversations.length}</em>
            </span>
            <ChatHistoryList items={conversations} activeId={activeConv}
              onOpen={openConv} onRename={renameConv} onDelete={deleteConv} />
          </>
        )}
        {!collapsed && !isChatHome && (
          <div className="side-group side-papers">
            <span className="side-group-label">
              {isGeneral ? "文档库" : "文献库"} <em>{papers.length}</em>
            </span>
            <Suspense fallback={null}>
              <PaperTree papers={papers} isGeneral={isGeneral} />
            </Suspense>
            {papers.length === 0 && (
              <p className="side-empty">{isGeneral ? "暂无文档，去上传一份 PDF" : "暂无论文，去上传一份 PDF"}</p>
            )}
          </div>
        )}

        {!collapsed && (
          <div className="side-stats num" data-testid="side-stats">
            {isGeneral ? `${papers.length} 份文档` : `${papers.length} 篇${refsCount ? ` · ${refsCount} refs` : ""}`}
          </div>
        )}

        {/* 6. 底部：用户行 + 状态点 */}
        <div className="side-footer">
          <span className="avatar">M</span>
          {!collapsed && <span className="side-user">Meridian Demo</span>}
          <span className={`status-dot ${health?.llm.available ? "dot-ok" : "dot-warn"}`}
            title={health
              ? `LLM ${health.llm.available ? `就绪(${health.llm.model})` : "不可用·抽取式降级"} · Dense ${health.dense ? "开" : "关"}`
              : "后端未连接"} />
        </div>
      </aside>

      <main className="main">
        {children}
      </main>

      {immersive && (
        <button className="immersive-exit" data-testid="immersive-exit"
          onClick={() => setImmersive(false)}>
          退出沉浸 <kbd>Esc</kbd>
        </button>
      )}
    </div>
  );
}

function PaperTree({ papers, isGeneral }: { papers: Paper[]; isGeneral: boolean }) {
  const params = useSearchParams();
  const currentPaper = params.get("paper");
  const famCount = new Map<string, number>();
  for (const p of papers) {
    if (p.family_id) famCount.set(p.family_id, (famCount.get(p.family_id) ?? 0) + 1);
  }
  return (
    <>
      {papers.map((p) => {
        const famN = p.family_id ? famCount.get(p.family_id) ?? 1 : 1;
        return (
          <Link key={p.id}
            href={`/chat?paper=${p.id}`}
            className={`side-paper ${currentPaper === p.id ? "active" : ""}`}
            title={p.title}>
            <span className="paper-top">
              {/* 双模式：族徽章/版本号仅学术文献渲染（普通文档无版本族概念） */}
              {!isGeneral && famN > 1 && (
                <span className="paper-fam" title={`同族 ${famN} 个版本`}>▦</span>
              )}
              <span className="paper-title">{p.title || "解析中…"}</span>
              {!isGeneral && p.version && <span className="paper-ver">{p.version}</span>}
            </span>
            <span className="paper-meta">
              {p.parsed ? `${p.page_count} 页 · ${relTime(p.created_at)}` : "解析中…"}
            </span>
          </Link>
        );
      })}
    </>
  );
}
