/**
 * components/AppShell：组合根（ShellProvider + IslandProvider + 侧栏框架）。
 * next/navigation 以可变路由桩替代；lib/api 的 HTTP 边界函数打桩。
 * 覆盖：侧栏品牌/导航/当前路由高亮/「更多」折叠组持久化/收起态（印章展开钮、模式切换钮、状态点）；
 * 首页最近对话与非首页文献树（族徽/版本/相对时间/空态/当前 ?paper= 高亮）；
 * 模式切换与普通模式导航过滤、非可见路由回退 /；窄屏一次性自动折叠（不落盘）；
 * 快捷键 Ctrl/⌘+K 新建、[ 折叠（输入控件聚焦不拦截）；会话打开/新建/改名/删除（成功与失败提示）；
 * conv-refresh 事件同步；document.title 路由映射；健康状态三态（就绪/降级/未连接）；
 * 沉浸态退出按钮；LLM 可用性翻转提示（经轮询触发）。
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import AppShell from "../AppShell";
import { useShell } from "../ShellContext";
import { convKeyFor } from "@/lib/api";
import type { Health, Paper } from "@/lib/api";

const nav = vi.hoisted(() => ({
  pathname: "/", search: "", push: vi.fn(), replace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => nav.pathname,
  useRouter: () => ({ push: nav.push, replace: nav.replace }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));

const apiMocks = vi.hoisted(() => ({
  fetchHealth: vi.fn(),
  listPapers: vi.fn(),
  listConversations: vi.fn(),
  renameConversation: vi.fn(),
  deleteConversation: vi.fn(),
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, ...apiMocks };
});

const healthOf = (over: Partial<Health> = {}): Health => ({
  status: "ok",
  llm: { configured: true, available: true, provider: "stub", model: "m1" },
  dense: true, papers: 2, ...over,
});

const paperOf = (over: Partial<Paper> = {}): Paper => ({
  id: "p1", title: "Attention Is All You Need", arxiv_id: "1706", page_count: 15,
  supersedes: "", parsed: true, docir_path: "", created_at: Math.floor(Date.now() / 1000), ...over,
});

const convOf = (over: Partial<{ id: string; title: string; turns: number; updated_at: number }> = {}) => ({
  id: "c1", title: "会话一", turns: 2, updated_at: Math.floor(Date.now() / 1000), ...over,
});

beforeEach(() => {
  nav.pathname = "/";
  nav.search = "";
  nav.push.mockReset();
  nav.replace.mockReset();
  window.localStorage.clear();
  apiMocks.fetchHealth.mockReset().mockResolvedValue(healthOf());
  apiMocks.listPapers.mockReset().mockResolvedValue([paperOf()]);
  apiMocks.listConversations.mockReset().mockResolvedValue([convOf()]);
  apiMocks.renameConversation.mockReset().mockResolvedValue(undefined);
  apiMocks.deleteConversation.mockReset().mockResolvedValue(undefined);
  Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: 1024 });
});

afterEach(() => {
  document.documentElement.removeAttribute("data-theme");
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const renderShell = (children = <div data-testid="child">主内容</div>) =>
  render(<AppShell>{children}</AppShell>);

/** 把挂载后已 resolve 的桩 promise 引起的 state 更新全部在 act 内冲掉（避免 act 警告）。 */
async function settle() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe("侧栏基础与导航", () => {
  test("品牌/跳转链接/主导航/「更多」折叠组（初始收起，点击展开并持久化）；当前路由高亮；主内容渲染", async () => {
    renderShell();
    expect(screen.getByRole("link", { name: "跳到主内容" }).getAttribute("href")).toBe("#main");
    expect(document.querySelector(".side-brand .seal")).toBeTruthy();
    expect(document.querySelector(".side-brand .wordmark, .side-brand .wm")).toBeTruthy();
    expect(document.querySelector("main#main")!.textContent).toBe("主内容");
    expect(screen.getByTestId("child")).toBeTruthy();

    const primary = [...document.querySelectorAll("nav[aria-label='主导航'] a")];
    expect(primary.map((a) => a.textContent)).toEqual(["对话", "文献库", "阅读器", "引用图谱", "检索发现"]);
    expect(primary.map((a) => a.getAttribute("href")))
      .toEqual(["/", "/library", "/reader", "/graph", "/discover"]);
    expect(primary[0].getAttribute("aria-current")).toBe("page");
    expect(primary[0].classList.contains("active")).toBe(true);
    expect(primary[1].getAttribute("aria-current")).toBeNull();
    expect(primary[0].getAttribute("title")).toBeNull();

    const more = screen.getByRole("button", { name: /更多/ });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    expect(document.querySelector(".side-more-group")).toBeNull();
    fireEvent.click(more);
    expect(more.getAttribute("aria-expanded")).toBe("true");
    const moreLinks = [...document.querySelectorAll(".side-more-group a")];
    expect(moreLinks.map((a) => a.textContent!.trim())).toEqual([
      "写作 Copilot", "研究缝隙", "记忆", "健康中心", "透明度中心", "评审导览",
    ]);
    expect(window.localStorage.getItem("meridian:nav-more")).toBe("1");

    // 文献/健康/会话加载
    await waitFor(() => expect(apiMocks.fetchHealth).toHaveBeenCalled());
    expect(apiMocks.listPapers).toHaveBeenCalledWith(false, "paper");
    expect(apiMocks.listConversations).toHaveBeenCalledWith(50, true, "paper");
    expect(document.title).toBe("对话 · Meridian");
  });

  test("「更多」初始展开来自 localStorage；收起态：印章即展开钮、导航仅图标、无更多折叠组、模式折叠钮与状态点", async () => {
    window.localStorage.setItem("meridian:nav-more", "1");
    window.localStorage.setItem("meridian:nav-collapsed", "1");
    renderShell();
    await settle();
    // 收起态：没有文字版「更多」折叠按钮（整组平铺为图标）
    expect(screen.queryByRole("button", { name: /更多/ })).toBeNull();

    // 收起态：只有印章按钮可展开，无侧栏字标与文字导航
    expect(document.querySelector(".side-brand")).toBeNull();
    const expand = screen.getByRole("button", { name: "展开侧边栏" });
    expect(expand.getAttribute("aria-expanded")).toBe("false");
    expect(expand.querySelector(".seal")).toBeTruthy();
    const primary = [...document.querySelectorAll("nav[aria-label='主导航'] a")];
    expect(primary[0].textContent).toBe("");
    expect(primary[0].getAttribute("title")).toBe("对话");
    // 收起态下「更多」组平铺为图标（无折叠按钮）
    expect(screen.queryByRole("button", { name: /更多/ })).toBeNull();
    expect(document.querySelectorAll("nav[aria-label='主导航'] ~ div a").length).toBe(6);

    // 收起态模式切换按钮：点击切普通模式后标签变成「切换到专业模式」
    const modeBtn = screen.getByTestId("mode-switch");
    expect(modeBtn.getAttribute("aria-label")).toBe("切换到普通模式");
    expect(modeBtn.getAttribute("title")).toBe("切换到普通模式");
    fireEvent.click(modeBtn);
    expect(screen.getByTestId("mode-switch").getAttribute("aria-label")).toBe("切换到专业模式");
    expect(window.localStorage.getItem("meridian:doc-mode")).toBe("general");
    // 收起态状态点为 role=img 带可访问名称
    const dot = document.querySelector(".status-dot[role='img']")!;
    expect(dot.getAttribute("aria-label")).toBe("LLM 就绪 · m1");   // 健康已返回，收起态仅保留状态点
    expect(dot.getAttribute("title")).toBe("LLM 就绪（m1） · Dense 开");

    fireEvent.click(expand);
    expect(window.localStorage.getItem("meridian:nav-collapsed")).toBe("0");
    expect(document.querySelector(".app")!.classList.contains("nav-collapsed")).toBe(false);
  });

  test("document.title 随路由映射（阅读器详情/书架/版本差异/未知路由）", async () => {
    const cases: Array<[string, string]> = [
      ["/reader/abc", "阅读器 · Meridian"],
      ["/reader", "书架 · Meridian"],
      ["/diff/x1", "版本差异 · Meridian"],
      ["/unknown-route", "科研助手 · Meridian"],
    ];
    for (const [path, title] of cases) {
      nav.pathname = path;
      const v = renderShell();
      expect(document.title).toBe(title);
      await settle();
      v.unmount();
    }
  });
});

describe("首页最近对话与非首页文献树", () => {
  test("首页：渲染最近对话列表（数量 + 条目）；点击条目写入活跃指针并广播 conv-open", async () => {
    const { container } = renderShell();
    await waitFor(() => expect(screen.getByText("会话一")).toBeTruthy());
    expect(container.querySelector(".side-section-head")!.textContent).toContain("最近对话");
    expect(container.querySelector(".side-section-count")!.textContent).toBe("1");
    expect(screen.getByLabelText("搜索会话")).toBeTruthy();

    fireEvent.click(screen.getByTestId("conv-item"));
    expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("c1");
    expect(nav.push).not.toHaveBeenCalled();   // 当前已在首页
  });

  // 会话列表接口失败（reject）：AppShell 静默降级为空列表，侧栏头计数 0、列表显示「暂无历史会话」，不抛错崩壳。
  test("会话列表加载失败：静默降级为计数 0 + 「暂无历史会话」空态", async () => {
    apiMocks.listConversations.mockRejectedValue(new Error("backend down"));
    const { container } = renderShell();
    await waitFor(() => expect(container.querySelector(".conv-empty")).toBeTruthy());
    expect(container.querySelector(".conv-empty")!.textContent).toBe("暂无历史会话");
    expect(container.querySelector(".side-section-count")!.textContent).toBe("0");
    expect(screen.getByLabelText("搜索会话")).toBeTruthy();
    expect(apiMocks.listConversations).toHaveBeenCalledWith(50, true, "paper");
  });

  test("非首页：文献树展示当前模式论文（标题/页数/刚刚/解析中/族徽/版本），?paper= 高亮；空列表提示", async () => {
    nav.pathname = "/library";
    nav.search = "paper=p2";
    apiMocks.listPapers.mockResolvedValue([
      paperOf({ id: "p1", title: "同族旧版", version: "v1", family_id: "f1" }),
      paperOf({ id: "p2", title: "同族新版", version: "v2", family_id: "f1" }),
      paperOf({ id: "p3", title: "", parsed: false, page_count: 0 }),
    ]);
    const { container } = renderShell();
    await waitFor(() => expect(container.querySelectorAll(".side-paper").length).toBe(3));
    expect(container.querySelector(".side-section-head")!.textContent).toContain("文献库");
    expect(container.querySelector(".side-section-count")!.textContent).toBe("3");
    const links = [...container.querySelectorAll(".side-paper")] as HTMLAnchorElement[];
    expect(links.map((a) => a.getAttribute("href")))
      .toEqual(["/chat?paper=p1", "/chat?paper=p2", "/chat?paper=p3"]);
    expect(links[1].classList.contains("active")).toBe(true);
    expect(links[0].classList.contains("active")).toBe(false);
    expect(links[0].querySelector(".paper-fam")!.getAttribute("title")).toBe("同族 2 个版本");
    expect(links[0].querySelector(".paper-ver")!.textContent).toBe("v1");
    expect(links[0].querySelector(".paper-meta")!.textContent).toBe("15 页 · 刚刚");
    expect(links[2].querySelector(".paper-title")!.textContent).toBe("解析中…");
    expect(links[2].querySelector(".paper-meta")!.textContent).toBe("解析中…");
    expect(links[2].querySelector(".paper-ver")).toBeNull();

    // 空文献列表：显示空态引导
    apiMocks.listPapers.mockResolvedValue([]);
    const v2 = renderShell();
    await waitFor(() => expect(v2.container.querySelector(".side-empty")).toBeTruthy());
    expect(v2.container.querySelector(".side-empty")!.textContent).toBe("暂无论文，去上传一份 PDF");
  });

  test("普通模式：导航只剩双模式页（无更多组），文献区标题「文档库」，空态文案为「暂无文档」", async () => {
    window.localStorage.setItem("meridian:doc-mode", "general");
    nav.pathname = "/library";
    apiMocks.listPapers.mockResolvedValue([]);
    const { container } = renderShell();
    await settle();
    await waitFor(() => expect(apiMocks.listPapers).toHaveBeenCalledWith(false, "general"));
    const primary = [...container.querySelectorAll("nav[aria-label='主导航'] a")].map((a) => a.textContent);
    expect(primary).toEqual(["对话", "文献库", "阅读器"]);
    expect(screen.queryByRole("button", { name: /更多/ })).toBeNull();
    await waitFor(() => expect(container.querySelector(".side-empty")!.textContent)
      .toBe("暂无文档，去上传一份 PDF"));
    expect(container.querySelector(".side-section-head")!.textContent).toContain("文档库");
    expect(container.querySelector(".mode-switch [data-testid='mode-general']")!.classList.contains("on"))
      .toBe(true);
  });

  test("普通模式停在学术专属页：router.replace 回首页对话", async () => {
    window.localStorage.setItem("meridian:doc-mode", "general");
    nav.pathname = "/graph";
    renderShell();
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/"));
    await settle();
  });

  test("手动切换普通模式：写入存储、切换后的导航即时过滤；普通模式内页面不触发回首页", async () => {
    renderShell();
    await settle();
    fireEvent.click(screen.getByTestId("mode-general"));
    expect(window.localStorage.getItem("meridian:doc-mode")).toBe("general");
    expect(screen.getByTestId("mode-general").classList.contains("on")).toBe(true);
    expect(screen.getByTestId("mode-scholar").classList.contains("on")).toBe(false);
    expect([...document.querySelectorAll("nav[aria-label='主导航'] a")].map((a) => a.textContent))
      .toEqual(["对话", "文献库", "阅读器"]);
    expect(nav.replace).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("mode-scholar"));
    expect(window.localStorage.getItem("meridian:doc-mode")).toBe("scholar");
  });

  test("侧栏折叠按钮与持久化；窄屏（<1024）挂载时一次性自动折叠且不落盘", async () => {
    const v = renderShell();
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "折叠侧边栏" }));
    expect(window.localStorage.getItem("meridian:nav-collapsed")).toBe("1");
    expect(v.container.querySelector(".app")!.classList.contains("nav-collapsed")).toBe(true);
    v.unmount();

    window.localStorage.removeItem("meridian:nav-collapsed");
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: 800 });
    const v2 = renderShell();
    await waitFor(() => expect(v2.container.querySelector(".app")!.classList.contains("nav-collapsed"))
      .toBe(true));
    expect(window.localStorage.getItem("meridian:nav-collapsed")).toBeNull();
  });
});

describe("快捷键与会话操作", () => {
  test("Ctrl+K / ⌘K 新建对话；[ 折叠侧栏（输入控件聚焦时不拦截）", async () => {
    nav.pathname = "/library";
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    const { container } = renderShell();
    await settle();
    const events: string[] = [];
    const onNew = () => events.push("new");
    window.addEventListener("meridian:conv-new", onNew);
    try {
      fireEvent.keyDown(window, { key: "k", ctrlKey: true });
      expect(events).toEqual(["new"]);
      expect(window.localStorage.getItem(convKeyFor("paper"))).toBeNull();
      expect(nav.push).toHaveBeenCalledWith("/");

      fireEvent.keyDown(window, { key: "K", metaKey: true });
      expect(events.length).toBe(2);

      const collapsedBefore = container.querySelector(".app")!.classList.contains("nav-collapsed");
      fireEvent.keyDown(window, { key: "[" });
      expect(container.querySelector(".app")!.classList.contains("nav-collapsed")).toBe(!collapsedBefore);

      // 输入控件聚焦时 [ 不拦截
      const input = document.createElement("input");
      document.body.appendChild(input);
      input.focus();
      fireEvent.keyDown(input, { key: "[" });
      expect(container.querySelector(".app")!.classList.contains("nav-collapsed")).toBe(!collapsedBefore);
      input.remove();
    } finally {
      window.removeEventListener("meridian:conv-new", onNew);
    }
  });

  test("新建对话链接（在首页不 push）与新会话广播", async () => {
    const events: string[] = [];
    const onNew = () => events.push("new");
    window.addEventListener("meridian:conv-new", onNew);
    try {
      window.localStorage.setItem(convKeyFor("paper"), "c1");
      const { container } = renderShell();
      await waitFor(() => expect(container.querySelector("[data-testid='conv-item']")).toBeTruthy());
      fireEvent.click(screen.getByTestId("new-chat"));
      expect(events).toEqual(["new"]);
      expect(window.localStorage.getItem(convKeyFor("paper"))).toBeNull();
      expect(nav.push).not.toHaveBeenCalled();
      expect(container.querySelector("[data-testid='conv-item']")).toBeTruthy();
    } finally {
      window.removeEventListener("meridian:conv-new", onNew);
    }
  });

  test("会话改名：成功广播 conv-refresh 重拉列表；失败经岛发错误 toast", async () => {
    const { container } = renderShell();
    await waitFor(() => expect(screen.getByText("会话一")).toBeTruthy());
    const listCalls = apiMocks.listConversations.mock.calls.length;

    // 打开「更多」→ 重命名 → Enter 提交
    fireEvent.click(container.querySelector(".conv-op")!);
    fireEvent.click(screen.getByRole("menuitem", { name: /重命名/ }));
    const input = screen.getByLabelText("会话标题");
    fireEvent.change(input, { target: { value: "新标题" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(apiMocks.renameConversation).toHaveBeenCalledWith("c1", "新标题");
    await waitFor(() => expect(apiMocks.listConversations.mock.calls.length).toBeGreaterThan(listCalls));

    apiMocks.renameConversation.mockRejectedValueOnce(new Error("boom"));
    fireEvent.click(container.querySelector(".conv-op")!);
    fireEvent.click(screen.getByRole("menuitem", { name: /重命名/ }));
    const input2 = screen.getByLabelText("会话标题");
    fireEvent.change(input2, { target: { value: "再改" } });
    fireEvent.keyDown(input2, { key: "Enter" });
    await waitFor(() => expect(container.querySelector(".toast-title")!.textContent).toBe("重命名失败"));
    await settle();
  });

  test("会话删除：确认后调删除接口、广播 conv-refresh/conv-deleted、活跃会话清空并提示成功；失败提示错误", async () => {
    window.localStorage.setItem(convKeyFor("paper"), "c1");
    const { container } = renderShell();
    await waitFor(() => expect(screen.getByText("会话一")).toBeTruthy());
    const events: string[] = [];
    const onRefresh = () => events.push("refresh");
    const onDeleted = (e: Event) => events.push(`deleted:${(e as CustomEvent<{ id: string }>).detail.id}`);
    window.addEventListener("meridian:conv-refresh", onRefresh);
    window.addEventListener("meridian:conv-deleted", onDeleted);
    try {
      fireEvent.click(container.querySelector(".conv-op")!);
      fireEvent.click(screen.getByRole("menuitem", { name: /删除/ }));
      const dialog = screen.getByRole("dialog");
      fireEvent.click(within(dialog).getByRole("button", { name: "删除" }));
      expect(apiMocks.deleteConversation).toHaveBeenCalledWith("c1");
      await waitFor(() => expect(container.querySelector(".toast-title")!.textContent).toBe("已删除会话"));
      expect(events).toContain("refresh");
      expect(events).toContain("deleted:c1");
      expect(window.localStorage.getItem(convKeyFor("paper"))).toBeNull();
      expect(container.querySelector("[data-testid='conv-item']")).toBeTruthy();

      // 删除失败：不发事件、不删本地指针，提示失败
      apiMocks.deleteConversation.mockRejectedValueOnce(new Error("denied"));
      window.localStorage.setItem(convKeyFor("paper"), "c1");
      fireEvent.click(container.querySelector(".conv-op")!);
      fireEvent.click(screen.getByRole("menuitem", { name: /删除/ }));
      const d2 = screen.getByRole("dialog");
      fireEvent.click(within(d2).getByRole("button", { name: "删除" }));
      await waitFor(() => expect(container.querySelector(".toast-title")!.textContent).toBe("删除会话失败"));
      expect(window.localStorage.getItem(convKeyFor("paper"))).toBe("c1");
      await settle();
    } finally {
      window.removeEventListener("meridian:conv-refresh", onRefresh);
      window.removeEventListener("meridian:conv-deleted", onDeleted);
    }
  });

  test("conv-refresh 事件：重拉会话列表并重读活跃会话指针", async () => {
    const { container } = renderShell();
    await waitFor(() => expect(screen.getByText("会话一")).toBeTruthy());
    const calls = apiMocks.listConversations.mock.calls.length;
    window.localStorage.setItem(convKeyFor("paper"), "c2");
    apiMocks.listConversations.mockResolvedValue([convOf({ id: "c2", title: "会话二" })]);
    await act(async () => {
      window.dispatchEvent(new CustomEvent("meridian:conv-refresh"));
    });
    await waitFor(() => expect(screen.getByText("会话二")).toBeTruthy());
    expect(apiMocks.listConversations.mock.calls.length).toBeGreaterThan(calls);
    expect(container.querySelector("[data-testid='conv-item']")!.classList.contains("active")).toBe(true);
    await settle();
  });
});

describe("健康状态与沉浸", () => {
  test("健康状态：就绪显示模型名与绿点；不可用显示降级文案与警示点；接口失败显示后端未连接", async () => {
    const v1 = renderShell();
    await waitFor(() => expect(v1.container.querySelector(".side-status-text")!.textContent)
      .toBe("LLM 就绪 · m1"));
    expect(v1.container.querySelector(".status-dot")!.classList.contains("dot-ok")).toBe(true);
    expect(v1.container.querySelector(".side-profile")!.getAttribute("title"))
      .toBe("LLM 就绪（m1） · Dense 开");
    v1.unmount();

    apiMocks.fetchHealth.mockResolvedValue(healthOf({
      llm: { configured: true, available: false, provider: "stub", model: "m1" }, dense: false,
    }));
    const v2 = renderShell();
    await waitFor(() => expect(v2.container.querySelector(".side-status-text")!.textContent)
      .toBe("LLM 不可用 · 抽取式降级"));
    expect(v2.container.querySelector(".status-dot")!.classList.contains("dot-warn")).toBe(true);
    expect(v2.container.querySelector(".side-profile")!.getAttribute("title"))
      .toBe("LLM 不可用 · 抽取式降级 · Dense 关");
    v2.unmount();

    apiMocks.fetchHealth.mockRejectedValue(new Error("offline"));
    const v3 = renderShell();
    await waitFor(() => expect(v3.container.querySelector(".side-status-text")!.textContent)
      .toBe("后端未连接"));
    expect(v3.container.querySelector(".side-profile")!.getAttribute("title")).toBe("后端未连接");
  });

  test("沉浸模式：子组件 setImmersive 后出现退出胶囊，点击退出；Esc 也退出", async () => {
    function ImmersiveBtn() {
      const { setImmersive } = useShell();
      return <button onClick={() => setImmersive(true)}>进沉浸</button>;
    }
    const { container } = renderShell(<><ImmersiveBtn /><div data-testid="child">主内容</div></>);
    await settle();
    fireEvent.click(screen.getByText("进沉浸"));
    expect(container.querySelector(".app")!.classList.contains("immersive")).toBe(true);
    const exit = screen.getByTestId("immersive-exit");
    expect(exit.textContent).toContain("退出沉浸");
    fireEvent.click(screen.getByText("进沉浸"));
    fireEvent.click(exit);
    expect(container.querySelector(".app")!.classList.contains("immersive")).toBe(false);
    fireEvent.click(screen.getByText("进沉浸"));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(container.querySelector(".app")!.classList.contains("immersive")).toBe(false);
  });

  test("LLM 可用性翻转：轮询发现由可用变不可用 → 发 info toast（每次变化只发一次）", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    apiMocks.fetchHealth
      .mockResolvedValueOnce(healthOf())
      .mockResolvedValue(healthOf({ llm: { configured: true, available: false, provider: "stub", model: "m1" } }));
    const { container } = renderShell();
    await waitFor(() => expect(container.querySelector(".side-status-text")!.textContent)
      .toBe("LLM 就绪 · m1"));
    await act(async () => { await vi.advanceTimersByTimeAsync(20100); });
    await waitFor(() => expect(container.querySelector(".toast-title")!.textContent)
      .toBe("LLM 不可用 · 已降级为抽取式证据模式"));
    // 再过一个周期（状态未再变化）不重复提示
    await act(async () => { await vi.advanceTimersByTimeAsync(20100); });
    expect(container.querySelectorAll(".toast").length).toBeLessThanOrEqual(1);
    vi.useRealTimers();
  });
});
