"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  Health, Paper, convKeyFor, deleteConversation, fetchHealth, listConversations, listPapers,
  renameConversation,
} from "@/lib/api";
import { IslandProvider, useIsland } from "@/lib/island";
import { lsGet, lsRemove, lsSet } from "@/lib/storage";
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

/** 路由 → 页面名（document.title 用；书架=列表页，阅读器=详情页）。 */
function pageTitle(pathname: string): string {
  if (pathname === "/") return "对话";
  if (pathname === "/library") return "文献库";
  if (pathname === "/reader") return "书架";
  if (pathname.startsWith("/reader/")) return "阅读器";
  if (pathname === "/graph") return "引用图谱";
  if (pathname === "/discover") return "检索发现";
  if (pathname === "/copilot") return "写作 Copilot";
  if (pathname === "/memory") return "记忆与研究状态";
  if (pathname === "/health") return "健康中心";
  if (pathname === "/audit") return "透明度中心";
  if (pathname === "/judge") return "评审导览";
  if (pathname.startsWith("/diff/")) return "版本差异";
  return "科研助手";
}

function relTime(ts: number): string {
  const s = Date.now() / 1000 - ts;
  // 数量词之间留空格，与同一行的「23 页」同一口径（此前「19天前」紧贴）
  if (s < 90) return "刚刚";
  if (s < 3600) return `${Math.round(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.round(s / 3600)} 小时前`;
  return `${Math.round(s / 86400)} 天前`;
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
  const { immersive, setImmersive, collapsed, toggleCollapsed, collapseAuto,
    docMode, setDocMode, modeReady } = useShell();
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
    if (!modeReady) return;   // 等模式恢复：否则普通模式会先按专业模式拉一轮（文献 / 健康 / 会话各两次）
    let alive = true;
    let parsing = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      try {
        // 双模式：侧栏文献树只展示当前模式的文档（general ↔ doc_type=general）
        const [ps, h] = await Promise.all([
          listPapers(false, isGeneral ? "general" : "paper"), fetchHealth(),
        ]);
        if (!alive) return;
        parsing = ps.some((p) => !p.parsed);
        setPapers(ps); setHealth(h);
      } catch { /* 后端未起时侧边栏静默降级 */ }
    };
    // 自适应轮询：有文献解析中才 6s 跟进进度；全部解析完降到 20s，标签页隐藏时暂停请求。
    const schedule = () => {
      if (!alive) return;
      if (timer !== undefined) clearTimeout(timer);
      timer = setTimeout(async () => {
        if (document.visibilityState !== "hidden") await load();
        schedule();
      }, parsing ? 6000 : 20000);
    };
    load().finally(schedule);
    const onVisible = () => {
      if (document.visibilityState === "visible") load().finally(schedule);
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      alive = false;
      if (timer !== undefined) clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isGeneral, modeReady]);

  // 最近对话：按模式过滤（专业/普通各自的历史）；conv-refresh 事件同步（chat 页广播）
  const convMode: "paper" | "general" = isGeneral ? "general" : "paper";
  const refreshConvs = useCallback(() => {
    listConversations(50, true, convMode).then(setConversations).catch(() => { /* 静默 */ });
  }, [convMode]);

  useEffect(() => {
    if (!modeReady) return;
    refreshConvs();
    setActiveConv(lsGet(convKeyFor(convMode)) ?? "");
    const onRefresh = () => {
      refreshConvs();
      setActiveConv(lsGet(convKeyFor(convMode)) ?? "");
    };
    window.addEventListener("meridian:conv-refresh", onRefresh);
    return () => window.removeEventListener("meridian:conv-refresh", onRefresh);
  }, [refreshConvs, convMode, modeReady]);

  // 窄屏一次性自动折叠（不监听 resize 防拉扯）。等 modeReady（存储偏好已从 localStorage
  // 恢复）再判定，且走不持久化的 collapseAuto——旧版先于恢复执行还顺手把「1」落盘，
  // 桌面窄视口用户存的「展开」偏好会被永久覆盖成「折叠」。
  useEffect(() => {
    if (!modeReady) return;
    if (window.innerWidth < 1024 && !collapsed) collapseAuto();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modeReady]);

  // 每页 document.title（读屏页漫游/浏览器标签页可辨识当前路由）
  useEffect(() => {
    document.title = `${pageTitle(pathname)} · Meridian`;
  }, [pathname]);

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
    lsSet(convKeyFor(convMode), id);
    setActiveConv(id);
    window.dispatchEvent(new CustomEvent("meridian:conv-open", { detail: { id } }));
    if (!isChatHome) router.push("/");
  };

  const newChat = useCallback(() => {
    lsRemove(convKeyFor(convMode));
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
          lsRemove(convKeyFor(convMode));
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
      {/* 跳转主内容：键盘用户的第一个可聚焦元素（聚焦态样式见 report「Needs CSS」） */}
      <a className="sr-only skip-link" href="#main">跳到主内容</a>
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
                    <span className="side-status-text">{statusText}</span>
                  </span>
                </div>
              )}
              {collapsed && (
                <span className={`status-dot ${llmOk ? "dot-ok" : "dot-warn"}`}
                  role="img" aria-label={statusText} title={statusTitle} />
              )}
            </div>
            <ThemeToggle />
          </div>
        </div>
      </aside>

      <main className="main" id="main" tabIndex={-1}>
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
            {/* relTime 在渲染期读 Date.now()：SSR 与客户端水合之间跨过分钟界时「刚刚 / 1 分钟前」
                文本不一致（水合报错）。suppressHydrationWarning 让 React 静默按客户端值收口，
                服务端 HTML 仍输出真实相对时间，显示串与语义不变 */}
            <span className="paper-meta" suppressHydrationWarning>
              {p.parsed ? `${p.page_count} 页 · ${relTime(p.created_at)}` : "解析中…"}
            </span>
          </Link>
        );
      })}
    </>
  );
}
