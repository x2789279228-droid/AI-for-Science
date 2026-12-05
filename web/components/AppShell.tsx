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
import ThemeToggle from "./ThemeToggle";
import Toast from "./ui/Toast";
import ChatHistoryList, { ConversationItem } from "./chat/ChatHistoryList";
import { Seal, Wordmark } from "./brand";
import {
  Activity, Chat, ChevronDown, Compass, Eye, Graph, Judge, Layers, Library, PanelLeft, Pen,
  Plus, Reader,
} from "./icons";

/** 跨组件会话协调事件（window CustomEvent）：
 *  conv-new（侧栏→chat：新建）/ conv-open（侧栏→chat：打开指定会话）
 *  conv-refresh（chat↔侧栏：列表已变，双方重拉）/ conv-deleted（侧栏→chat：删除回传） */

interface NavItem {
  href: string;
  label: string;
  Icon: (p: { size?: number; className?: string }) => React.JSX.Element;
  /** 双模式可见性：缺省=仅专业模式（学术专属页）；"both"=两模式都显示 */
  modes?: "both";
}

/** 主导航（Kimi 式）：前 5 项常驻，其余收进「更多」折叠组 */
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

/** 组合根:Shell(沉浸/折叠信号) + Island(全局事件 → Toast) */
export default function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <ShellProvider>
      <IslandProvider>
        <ShellFrame>{children}</ShellFrame>
        <Toast />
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

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        // 双模式：侧栏文献树只展示当前模式的文档（general ↔ doc_type=general）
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

  // LLM 可用性翻转 → Toast 提示（每次状态变化只提示一次）
  useEffect(() => {
    const avail = health?.llm.available;
    if (avail === undefined) return;
    if (llmPrev.current !== null && llmPrev.current !== avail) {
      island.emit(avail
        ? { key: "llm", kind: "info", title: `LLM 已就绪（${health?.llm.model ?? ""}）` }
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
        island.emit({ key: "qa", kind: "success", title: "已删除会话" });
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

  const navItems = (items: NavItem[]) =>
    items.filter((n) => !isGeneral || n.modes === "both").map(({ href, label, Icon }) => (
      <Link key={href} href={href}
        title={collapsed ? label : undefined}
        aria-current={navActive(href, pathname) ? "page" : undefined}
        className={`side-item${navActive(href, pathname) ? " active" : ""}`}>
        <Icon size={18} />
        {!collapsed && <span>{label}</span>}
      </Link>
    ));

  const llmOk = health?.llm.available === true;
  const statusTitle = health
    ? `LLM ${llmOk ? `就绪（${health.llm.model}）` : "不可用 · 抽取式降级"} · Dense ${health.dense ? "开" : "关"}`
    : "后端未连接";
  const statusText = !health ? "后端未连接"
    : llmOk ? `LLM 就绪 · ${health.llm.model}` : "LLM 不可用 · 抽取式降级";

  return (
    <div className={`app${immersive ? " immersive" : ""}${collapsed ? " nav-collapsed" : ""}`}>
      <aside className="sidebar">
        {/* 1. 印章 + 字标 + 折叠钮（收起态：印章本身即展开钮） */}
        <div className="side-head">
          {collapsed ? (
            <button className="icon-btn" onClick={toggleCollapsed}
              title="展开侧边栏（[）" aria-label="展开侧边栏" aria-expanded={false}>
              <Seal size={24} />
            </button>
          ) : (
            <>
              <div className="side-brand">
                <Seal size={26} />
                <Wordmark className="wm-sm" />
              </div>
              <button className="icon-btn sm" onClick={toggleCollapsed}
                title="折叠侧边栏（[）" aria-label="折叠侧边栏" aria-expanded={true}>
                <PanelLeft size={16} />
              </button>
            </>
          )}
        </div>

        {/* 2. 导航 + 上下文区块（整体滚动） */}
        <div className="side-scroll">
          <nav className="side-group" aria-label="对话">
            <a className="side-item" href="/" title="新建对话（Ctrl K）" data-testid="new-chat"
              onClick={(e) => { e.preventDefault(); newChat(); }}>
              <Plus size={18} />
              {!collapsed && <span>新建对话</span>}
              {!collapsed && <span className="kbd side-item-hint">Ctrl K</span>}
            </a>
          </nav>

          <nav className="side-group" aria-label="主导航">
            {navItems(NAV_PRIMARY)}
          </nav>

          {/* 学术专属模块收进「更多」；普通模式整组隐藏；收起态平铺为图标 */}
          {!isGeneral && (
            <div className="side-group">
              {!collapsed && (
                <button className="side-item side-more" onClick={toggleMore}
                  aria-expanded={moreOpen} title="更多模块">
                  <ChevronDown size={16} className={`side-caret${moreOpen ? " open" : ""}`} />
                  <span>更多</span>
                </button>
              )}
              {!collapsed && moreOpen && (
                <div className="side-more-group">{navItems(NAV_MORE)}</div>
              )}
              {collapsed && navItems(NAV_MORE)}
            </div>
          )}

          {/* 首页对话 → 最近对话；其他页 → 文献树 */}
          {!collapsed && isChatHome && (
            <section className="side-section">
              <div className="side-section-head">
                <span>最近对话</span>
                <span className="side-section-count">{conversations.length}</span>
              </div>
              <ChatHistoryList items={conversations} activeId={activeConv}
                onOpen={openConv} onRename={renameConv} onDelete={deleteConv} />
            </section>
          )}
          {!collapsed && !isChatHome && (
            <section className="side-section side-papers">
              <div className="side-section-head">
                <span>{isGeneral ? "文档库" : "文献库"}</span>
                <span className="side-section-count">{papers.length}</span>
              </div>
              <Suspense fallback={null}>
                <PaperTree papers={papers} isGeneral={isGeneral} />
              </Suspense>
              {papers.length === 0 && (
                <p className="side-empty">{isGeneral ? "暂无文档，去上传一份 PDF" : "暂无论文，去上传一份 PDF"}</p>
              )}
            </section>
          )}
        </div>

        {/* 3. 底部：模式切换 + 身份/状态行 + 月相钮 */}
        <div className="side-foot">
          {!collapsed ? (
            <div className="seg mode-switch" data-testid="mode-switch" role="group" aria-label="文档模式">
              <button className={!isGeneral ? "on" : ""} data-testid="mode-scholar"
                onClick={() => setDocMode("scholar")}
                title="专业模式：学术论文全功能（图谱/发现/写作/治理）">
                专业模式
              </button>
              <button className={isGeneral ? "on" : ""} data-testid="mode-general"
                onClick={() => setDocMode("general")}
                title="普通模式：任意 PDF 文档的阅读与问答（教材/报告/合同）">
                普通模式
              </button>
            </div>
          ) : (
            <button className="icon-btn" data-testid="mode-switch"
              title={isGeneral ? "切换到专业模式" : "切换到普通模式"}
              aria-label={isGeneral ? "切换到专业模式" : "切换到普通模式"}
              onClick={() => setDocMode(isGeneral ? "scholar" : "general")}>
              <Reader size={18} />
            </button>
          )}
          <div className="side-foot-row">
            <div className="side-profile" title={statusTitle}>
              <span className="avatar" aria-hidden><Seal size={18} /></span>
              {!collapsed && (
                <div className="side-profile-meta">
                  <span className="side-profile-name">Meridian</span>
                  <span className="side-profile-status">
                    <span className={`status-dot ${llmOk ? "dot-ok" : "dot-warn"}`} />
                    {statusText}
                  </span>
                </div>
              )}
              {collapsed && (
                <span className={`status-dot ${llmOk ? "dot-ok" : "dot-warn"}`} />
              )}
            </div>
            <ThemeToggle />
          </div>
        </div>
      </aside>

      <main className="main">
        {children}
      </main>

      {immersive && (
        <button className="immersive-exit" data-testid="immersive-exit"
          onClick={() => setImmersive(false)}>
          退出沉浸 <span className="kbd">Esc</span>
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
            className={`side-paper${currentPaper === p.id ? " active" : ""}`}
            title={p.title}>
            <span className="paper-top">
              {/* 双模式：族徽章/版本号仅学术文献渲染（普通文档无版本族概念） */}
              {!isGeneral && famN > 1 && (
                <span className="paper-fam" title={`同族 ${famN} 个版本`}><Layers size={12} /></span>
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
