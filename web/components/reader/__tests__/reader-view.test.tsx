/**
 * components/reader/ReaderView.tsx：阅读器页面编排层（域 hooks / next 路由 / ShellContext / PdfScroller /
 * PdfAnchored 以可控桩替代；HTTP 经 fetch 打桩）。
 * 覆盖：大纲加载中与失败重试；主界面（工具栏/状态条/标题树/右栏/图与表）与三视图切换；
 * 文本块渲染（标题/段落/公式块/无 latex 公式/锚点说明/划线徽章/悬停回调/聚焦高亮）；
 * 阅读顺序开关与 demo/recorded/simulated 三级还原；页内过滤与全文搜索面板、命中跳转（同页定位 + 跨页 pendingBid）；
 * 引用芯片跳转与普通文档降级（隐藏 References/顺序开关/无引用 chip）；References 含金量懒加载与隐藏凑数；
 * 划词/悬停/确认框/沉浸目录/侧栏开合/toast；导出 MD/HTML（确认、成功、失败）与服务端 PDF 导出（原位/双语、
 * 溢出补遗、失败）；URL page 同步与 bbox 聚焦；pdf-bilingual 翻页锚定、focusBbox 驱动 PdfScroller 滚动；
 * j/k 块导航、TOC 章节导航、快捷键回调装配；toast 定时自清；ReaderPageFallback。
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, test, vi } from "vitest";

import ReaderView, { ReaderPageFallback } from "../ReaderView";
import Toast from "@/components/ui/Toast";
import { IslandProvider } from "@/lib/island";
import { API } from "@/lib/api";
import type { Block, OutlinePayload, PagePayload } from "@/features/reader/docir-types";
import type { Paper } from "@/lib/api";


const nav = vi.hoisted(() => ({ search: "", params: { id: "p1" } }));
vi.mock("next/navigation", () => ({
  useParams: () => nav.params,
  useSearchParams: () => new URLSearchParams(nav.search),
}));

const shell = vi.hoisted(() => ({ immersive: false, setImmersive: vi.fn() }));
vi.mock("@/components/ShellContext", () => ({ useShell: () => shell }));

const pdfMocks = vi.hoisted(() => ({
  scroller: null as Record<string, unknown> | null,
  anchored: null as Record<string, unknown> | null,
  scrollToPage: vi.fn(),
}));

vi.mock("@/components/reader/PdfScroller", async () => {
  const React = await import("react");
  return {
    default: React.forwardRef(function MockPdfScroller(
      props: Record<string, unknown>, ref: React.ForwardedRef<unknown>,
    ) {
      pdfMocks.scroller = props;
      React.useImperativeHandle(ref, () => ({ scrollToPage: pdfMocks.scrollToPage, getElement: () => null }));
      return React.createElement("div", { "data-testid": "pdf-scroller" });
    }),
  };
});

vi.mock("@/components/PdfAnchored", async () => {
  const React = await import("react");
  return {
    default: (props: Record<string, unknown>) => {
      pdfMocks.anchored = props;
      return React.createElement("div", { "data-testid": "pdf-anchored" });
    },
  };
});

const hooks = vi.hoisted(() => ({
  docir: null as unknown as (...a: unknown[]) => unknown,
  translate: null as unknown as (...a: unknown[]) => unknown,
  paneSync: null as unknown as (...a: unknown[]) => unknown,
  readingPos: null as unknown as (...a: unknown[]) => unknown,
  selection: null as unknown as (...a: unknown[]) => unknown,
  blockJump: null as unknown as (...a: unknown[]) => unknown,
  refNav: null as unknown as (...a: unknown[]) => unknown,
  fts: null as unknown as (...a: unknown[]) => unknown,
  shortcuts: null as unknown as (...a: unknown[]) => unknown,
  confirm: null as unknown as (...a: unknown[]) => unknown,
}));

vi.mock("@/features/reader/useDocir", () => ({ useDocir: (...a: unknown[]) => hooks.docir(...a) }));
vi.mock("@/features/reader/useReaderTranslate", () => ({ useReaderTranslate: (...a: unknown[]) => hooks.translate(...a) }));
vi.mock("@/features/reader/usePaneSync", () => ({ usePaneSync: (...a: unknown[]) => hooks.paneSync(...a) }));
vi.mock("@/features/reader/useReadingPos", () => ({ useReadingPos: (...a: unknown[]) => hooks.readingPos(...a) }));
vi.mock("@/features/reader/useSelectionAnnotate", () => ({ useSelectionAnnotate: (...a: unknown[]) => hooks.selection(...a) }));
vi.mock("@/features/reader/useBlockJump", () => ({ useBlockJump: (...a: unknown[]) => hooks.blockJump(...a) }));
vi.mock("@/features/reader/useRefNav", () => ({ useRefNav: (...a: unknown[]) => hooks.refNav(...a) }));
vi.mock("@/features/reader/useFullTextSearch", () => ({ useFullTextSearch: (...a: unknown[]) => hooks.fts(...a) }));
vi.mock("@/features/reader/useReaderShortcuts", () => ({ useReaderShortcuts: (...a: unknown[]) => hooks.shortcuts(...a) }));
vi.mock("@/features/reader/useConfirmDialog", () => ({ useConfirmDialog: () => hooks.confirm() }));

const paperOf = (over: Partial<Paper> = {}): Paper => ({
  id: "p1", title: "测试论文", arxiv_id: "1706.03762", page_count: 10, supersedes: "",
  parsed: true, docir_path: "", created_at: 0, ...over,
});

const OUTLINE: OutlinePayload = {
  meta: {
    title: "测试论文", arxiv_id: "1706.03762", page_count: 10,
    parse_engine: "mineru", quality: { formula_count: 2 }, scanned: true, long_doc: true,
  },
  toc: [
    { level: 1, title: "1 引言", page: 0, id: "s1" },
    { level: 2, title: "1.1 背景", page: 0, id: "s2" },
    { level: 1, title: "2 方法", page: 1, id: "s3" },
  ],
  references: [
    { index: 2, title: "Ref Two", arxiv_id: "1706.03762v2" },
    { index: 1, raw: "Ref One raw" },
  ],
  figures: [
    { id: "f1", page: 0, caption: "图注", image_path: "img/img1.png" },
    { id: "f2", page: 1, caption: "第二页图" },
  ],
  pages: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
  block_count: 5, tables_count: 1,
};

const BLOCKS: Block[] = [
  { id: "b1", type: "paragraph", text: "引言段落 提到 $x$ [1]", page: 1, bbox: [0.1, 0.2, 0.9, 0.4], section_path: "1 引言" },
  { id: "b2", type: "heading", text: "标题块", page: 1, bbox: [0.1, 0.05, 0.9, 0.1], section_path: "1 引言" },
  { id: "b3", type: "formula", text: "", latex: "E=mc^2", page: 1, bbox: [0.2, 0.5, 0.8, 0.6], section_path: "_front" },
  { id: "b4", type: "formula", text: "raw formula $y$", latex: null, page: 1, bbox: undefined as unknown as number[], section_path: "" },
];

const PAGE_DATA: PagePayload = {
  blocks: BLOCKS,
  tables: [{ id: "t1", page: 0, markdown: "|a|b|" }],
  figures: [
    { id: "f1", page: 0, caption: "图注 $a$", image_path: "img/img1.png" },
    { id: "f9", page: 1, caption: "别页图" },
  ],
};

const captured: Record<string, unknown> = {};

const scrollIntoViewSpy = vi.fn();
beforeAll(() => {
  Element.prototype.scrollIntoView = scrollIntoViewSpy as unknown as typeof Element.prototype.scrollIntoView;
});

let fetchMock: ReturnType<typeof vi.fn>;
let createURL: ReturnType<typeof vi.fn>;
let revokeURL: ReturnType<typeof vi.fn>;
let anchorClick: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  nav.search = "";
  nav.params = { id: "p1" };
  shell.immersive = false;
  shell.setImmersive = vi.fn();
  pdfMocks.scroller = null;
  pdfMocks.anchored = null;
  pdfMocks.scrollToPage.mockReset();
  scrollIntoViewSpy.mockClear();
  for (const k of Object.keys(captured)) delete captured[k];
  window.localStorage.clear();
  window.history.replaceState(null, "", "/");
  fetchMock = vi.fn().mockImplementation(async (url: string) => {
    // 默认 ref-quality 返回无 qualities 载荷：不触发 ReaderView 的 setRefQuality（测试内按需覆盖）
    if (String(url).includes("/ref-quality")) return { ok: true, json: async () => ({}) };
    return { ok: false, status: 404, statusText: "Not Found", json: async () => ({ detail: "nf" }) };
  });
  vi.stubGlobal("fetch", fetchMock);
  createURL = vi.fn(() => "blob:x");
  revokeURL = vi.fn();
  Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createURL });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revokeURL });
  anchorClick = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  setupHooks();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function setupHooks(over: {
  docir?: Record<string, unknown>;
  tr?: Record<string, unknown>;
  ps?: Record<string, unknown>;
  sel?: Record<string, unknown>;
  bj?: Record<string, unknown>;
  rn?: Record<string, unknown>;
  fts?: Record<string, unknown>;
  confirm?: Record<string, unknown>;
} = {}) {
  const docirState: Record<string, unknown> = {
    paper: paperOf(), paperErr: null, paperRetry: 0, setPaperRetry: vi.fn(),
    outline: OUTLINE, outlineErr: null, setOutlineRetry: vi.fn(),
    pageData: PAGE_DATA, loadedPage: 1, pageLoading: false, page: 1,
    setPage: vi.fn(), fetchPage: vi.fn(), ...over.docir,
  };
  hooks.docir = vi.fn((...args: unknown[]) => { captured.docirArgs = args; return docirState; }) as unknown as typeof hooks.docir;

  const trState: Record<string, unknown> = {
    trans: { b1: { text: "译文一", format_ok: true } },
    transLang: "zh", setTransLang: vi.fn(), translating: null, translatingAll: false,
    translatePage: vi.fn(), translateOneBlock: vi.fn(), translateAll: vi.fn(), stopTranslateAll: vi.fn(),
    autoHover: false, toggleAutoHover: vi.fn(), hoverTrans: null, setHoverTrans: vi.fn(),
    onBlockEnter: vi.fn(), onBlockLeave: vi.fn(), ...over.tr,
  };
  hooks.translate = vi.fn((opts: unknown) => { captured.translateOpts = opts; return trState; }) as unknown as typeof hooks.translate;

  const psState: Record<string, unknown> = {
    origPaneRef: { current: null }, zhPaneRef: { current: null }, pdfBiPaneRef: { current: null },
    textPaneRef: { current: null }, markSync: vi.fn(), trackSection: vi.fn(),
    activeSectionId: null, ...over.ps,
  };
  hooks.paneSync = vi.fn((...args: unknown[]) => { captured.paneSyncArgs = args; return psState; }) as unknown as typeof hooks.paneSync;

  hooks.readingPos = vi.fn((...args: unknown[]) => { captured.readingPosArgs = args; }) as unknown as typeof hooks.readingPos;

  const selState: Record<string, unknown> = {
    sel: null, setSel: vi.fn(), onTextMouseUp: vi.fn(), annos: [], annoBusy: false,
    addHighlight: vi.fn(), removeHighlight: vi.fn(), ...over.sel,
  };
  hooks.selection = vi.fn((...args: unknown[]) => { captured.selectionArgs = args; return selState; }) as unknown as typeof hooks.selection;

  const bjState: Record<string, unknown> = {
    pendingSection: null, setPendingSection: vi.fn(), pendingBid: null, setPendingBid: vi.fn(),
    gotoSection: vi.fn(), ...over.bj,
  };
  hooks.blockJump = vi.fn((opts: unknown) => { captured.bjOpts = opts; return bjState; }) as unknown as typeof hooks.blockJump;

  const rnState: Record<string, unknown> = {
    highlightRef: null, setHighlightRef: vi.fn(), refsOpen: false, setRefsOpen: vi.fn(),
    refsPanelRef: { current: null }, gotoRef: vi.fn(), jumpFromRef: vi.fn(),
    libraryArxivIds: new Set(["1706.03762"]), ...over.rn,
  };
  hooks.refNav = vi.fn((opts: unknown) => { captured.rnOpts = opts; return rnState; }) as unknown as typeof hooks.refNav;

  const ftsState: Record<string, unknown> = {
    searchHits: null, searching: false, clearHits: vi.fn(), ...over.fts,
  };
  hooks.fts = vi.fn((...args: unknown[]) => { captured.ftsArgs = args; return ftsState; }) as unknown as typeof hooks.fts;

  hooks.shortcuts = vi.fn((opts: unknown) => { captured.shortcutOpts = opts; }) as unknown as typeof hooks.shortcuts;

  const confirmState: Record<string, unknown> = {
    confirmState: null, askConfirm: vi.fn().mockResolvedValue(true), settleConfirm: vi.fn(), ...over.confirm,
  };
  hooks.confirm = vi.fn(() => confirmState) as unknown as typeof hooks.confirm;

  return { docirState, trState, psState, selState, bjState, rnState, ftsState, confirmState };
}

const renderView = () => render(
  <IslandProvider>
    <ReaderView />
    <Toast />
  </IslandProvider>,
);

const blockEl = (container: HTMLElement, id: string) =>
  container.querySelector(`[data-bid="${id}"]`) as HTMLElement | null;

describe("加载与错误态", () => {
  test("outline 未到：显示加载大纲提示", () => {
    setupHooks({ docir: { outline: null } });
    renderView();
    expect(screen.getByText("加载大纲中…（若刚上传请等解析完成）")).toBeTruthy();
  });

  test("outline 失败：空态显式暴露错误与重试按钮，点击重试递增 setOutlineRetry", () => {
    const setOutlineRetry = vi.fn();
    setupHooks({ docir: { outline: null, outlineErr: "HTTP 500", setOutlineRetry } });
    renderView();
    const box = screen.getByTestId("outline-error");
    expect(box.textContent).toContain("大纲加载失败");
    expect(box.textContent).toContain("标题树与正文页码读取失败：HTTP 500。");
    fireEvent.click(screen.getByTestId("outline-retry"));
    expect(setOutlineRetry).toHaveBeenCalledTimes(1);
    const updater = setOutlineRetry.mock.calls[0][0] as (n: number) => number;
    expect(updater(3)).toBe(4);
  });

  test("ReaderPageFallback 渲染加载中", () => {
    const { container } = render(<ReaderPageFallback />);
    expect(container.textContent).toContain("加载中…");
  });
});

describe("主视图与页块渲染", () => {
  test("pdf 视图（默认）：工具栏/状态条/标题树/右栏/本页图表与侧栏；References 不显示；hook 参数传递", () => {
    const { container } = renderView();
    expect(captured.docirArgs).toEqual(["p1", 0, expect.any(Function)]);
    expect(screen.getByRole("heading", { name: "测试论文" })).toBeTruthy();
    const status = container.querySelector(".rd-status")!.textContent!;
    expect(status).toContain("第 1 页");
    expect(status).toContain("10 页");
    expect(status).toContain("5 blocks");
    expect(status).toContain("1 表 · 2 图 · 2 公式");
    expect(container.querySelector(".toc-panel")!.querySelectorAll(".toc-item").length).toBe(3);
    expect(container.querySelector(".rd-layout")!.classList.contains("with-side")).toBe(true);
    expect(container.querySelector("aside.rd-side")!.getAttribute("aria-label")).toBe("批注与图表索引");
    expect(container.textContent).toContain("图表索引（2）");
    expect(container.querySelector(".rd-refs")).toBeNull();   // pdf 视图不显示 References
    // 本页图表：f1（page 0 → 第 1 页）渲染缩略图卡；f9 属于下一页不出现
    const figImgs = [...container.querySelectorAll(".rd-fig-img")] as HTMLImageElement[];
    expect(figImgs.length).toBe(1);
    expect(figImgs[0].getAttribute("src")).toBe(`${API}/api/papers/p1/figure/f1`);
    expect(container.textContent).toContain("表格 t1（第 1 页）");
    // panes：pdf 视图渲染连续滚动
    expect(pdfMocks.scroller).toMatchObject({
      paperId: "p1", page: 1, totalPages: 10, annotations: [], bbox: undefined,
    });
    // 无浮层
    expect(container.querySelector(".rd-pop")).toBeNull();
    expect(container.querySelector(".rd-hover-pop")).toBeNull();
  });

  test("切到 DocIR 文本视图：标题/段落引用 chip/公式块/无 latex 公式/锚点说明/划线徽章/悬停回调/阅读顺序开关", () => {
    const { container } = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    expect(container.querySelector(".rd-layout")).toBeTruthy();
    const items = [...container.querySelectorAll(".block-item")];
    expect(items.length).toBe(4);

    // 标题块 → <b>；段落 → CitationChips（[1] chip 可点）
    const b2 = blockEl(container, "b2")!;
    expect(b2.querySelector("b")!.textContent).toBe("标题块");
    const b1 = blockEl(container, "b1")!;
    expect(b1.querySelector(".rd-inline-math .katex")).toBeTruthy();
    const citeChip = b1.querySelector(".anchor-chip")!;
    expect(citeChip.textContent).toBe("[1]");
    fireEvent.click(citeChip);
    expect((hooks.refNav as unknown as { mock: { results: Array<{ value: { gotoRef: ReturnType<typeof vi.fn> } }> } }).mock.results[0].value.gotoRef)
      .toHaveBeenCalledWith(1);

    // 公式块与无 latex 公式
    const b3 = blockEl(container, "b3")!;
    expect(b3.querySelector(".formula-block .katex")).toBeTruthy();
    expect(b3.querySelector(".block-anchor")!.textContent).toContain("§前言");
    expect(b3.querySelector(".block-anchor")!.textContent).toContain("formula");
    expect(b3.querySelector(".block-anchor")!.textContent).toContain("bbox [0.20, 0.50, 0.80, 0.60]");
    const b4 = blockEl(container, "b4")!;
    expect(b4.querySelector(".formula-block")).toBeNull();
    expect(b4.querySelector(".rd-inline-math .katex")).toBeTruthy();
    expect(b4.querySelector(".block-anchor")!.textContent).toContain("bbox —");
    expect(b4.querySelector(".block-anchor")!.textContent).toContain("§前言");

    // 悬停回调
    const trValue = (hooks.translate as unknown as {
      mock: { results: Array<{ value: { onBlockEnter: ReturnType<typeof vi.fn>; onBlockLeave: ReturnType<typeof vi.fn> } }> };
    }).mock.results[0].value;
    fireEvent.mouseEnter(b1);
    expect(trValue.onBlockEnter).toHaveBeenCalledWith(expect.anything(), "b1");
    fireEvent.mouseLeave(b1);
    expect(trValue.onBlockLeave).toHaveBeenCalled();

    // 阅读顺序开关：默认重排后（正确序），点击 → 模拟序（x0 启发）
    const toggle = container.querySelector(".rd-order-toggle")!;
    expect(toggle.textContent).toContain("阅读顺序：重排后（正确序）");
    fireEvent.click(toggle);
    expect(container.querySelector(".rd-order-toggle")!.textContent).toContain("模拟序（x0 启发）");
    expect(container.querySelector(".rd-order-toggle .dot.warn")).toBeTruthy();
    expect(b1.className).toContain("rd-order-warn");
    fireEvent.click(container.querySelector(".rd-order-toggle")!);
    expect(container.querySelector(".rd-order-toggle")!.textContent).toContain("重排后（正确序）");
  });

  test("阅读顺序 off 三级模式：demo 素材 → 原始序（乱序演示）红；解析记录 → 原始序（解析记录）红并重排", () => {
    const rawOrder = { page: 1, x0_order: [0.2, 0.1] };
    setupHooks({ docir: { outline: { ...OUTLINE, meta: { ...OUTLINE.meta, demo_raw_order: rawOrder } } } });
    const { container, unmount } = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    fireEvent.click(container.querySelector(".rd-order-toggle")!);
    expect(container.querySelector(".rd-order-toggle")!.textContent).toContain("原始序（乱序演示）");
    expect(container.querySelector(".rd-order-toggle .dot.danger")).toBeTruthy();
    // 重排后 b1（x0=0.1）应位于 b2（x0=0.1）之后；block-anchor 标 原始序 #
    const ids = [...container.querySelectorAll(".block-item")].map((el) => el.getAttribute("data-bid"));
    expect(ids.indexOf("b3")).toBeLessThan(ids.indexOf("b1"));   // x0=0.2 的 b3 在 x0=0.1 的 b1 前
    expect(container.querySelector(".block-anchor")!.textContent).toContain("原始序 #");
    unmount();

    setupHooks({ docir: { outline: { ...OUTLINE, meta: { ...OUTLINE.meta, raw_orders: { "0": [1, 0, 2, 3] } } } } });
    const v2 = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    fireEvent.click(v2.container.querySelector(".rd-order-toggle")!);
    expect(v2.container.querySelector(".rd-order-toggle")!.textContent).toContain("原始序（解析记录）");
    const ids2 = [...v2.container.querySelectorAll(".block-item")].map((el) => el.getAttribute("data-bid"));
    expect(ids2[0]).toBe("b2");
    expect(ids2[1]).toBe("b1");
  });

  test("批注徽章：有划线块显示「划线」钮，点击删除回调 removeHighlight 且不触发块其它动作", () => {
    const annos = [{ id: "a1", block_id: "b1", page: 1, quote: "被划线引文", note: "", bbox: [0, 0, 1, 1], created_at: 0 }];
    setupHooks({ sel: { annos } });
    const { container } = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    const b1 = blockEl(container, "b1")!;
    const badge = b1.querySelector(".anno-badge") as HTMLButtonElement;
    expect(badge.textContent).toContain("划线");
    expect(badge.getAttribute("title")).toBe("删除划线：被划线引文");
    fireEvent.click(badge);
    expect((captured.selectionArgs as unknown[]).length).toBe(3);
    const remove = (hooks.selection as unknown as { mock: { results: Array<{ value: { removeHighlight: ReturnType<typeof vi.fn> } }> } }).mock.results[0].value.removeHighlight;
    expect(remove).toHaveBeenCalledWith("a1");
    expect(blockEl(container, "b3")!.querySelector(".anno-badge")).toBeNull();
  });

  test("普通文档（doc_type=general）：隐藏顺序开关与 References、引用不作 chip、工具栏显示文档信息", () => {
    setupHooks({
      docir: { paper: paperOf({ doc_type: "general", title: "普通文档" }) },
      rn: { libraryArxivIds: new Set<string>() },
    });
    const { container } = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    expect(container.querySelector(".rd-order-toggle")).toBeNull();
    expect(container.querySelector(".rd-refs")).toBeNull();
    expect(container.querySelector(".anchor-chip")).toBeNull();   // [1] 纯文本，不是引用 chip
    expect(container.querySelector(".block-item")!.textContent).toContain("[1]");
    fireEvent.click(screen.getByTestId("reader-more"));
    const items = [...screen.getByTestId("reader-more-pop").querySelectorAll("[role='menuitem']")];
    expect(items[4].textContent).toBe("文档信息");
  });
});

describe("搜索（页内过滤 / 全文面板）", () => {
  test("页内搜索过滤块文本，无匹配显示空态；切到全文调用 clearHits 并显示搜索面板", () => {
    const clearHits = vi.fn();
    setupHooks({ fts: { clearHits } });
    const { container } = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    const input = screen.getByLabelText("页内搜索") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "引言" } });
    expect([...container.querySelectorAll(".block-item")].map((e) => e.getAttribute("data-bid")))
      .toEqual(["b1"]);
    fireEvent.change(input, { target: { value: "不存在的词" } });
    expect(container.querySelectorAll(".block-item").length).toBe(0);
    expect(container.textContent).toContain("本页无匹配内容。");
    fireEvent.change(input, { target: { value: "" } });
    expect(container.querySelectorAll(".block-item").length).toBe(4);

    // 切全文模式：query 长度 <2 不出面板；≥2 且有命中出面板
    fireEvent.click([...container.querySelectorAll("button")].find((b) => b.textContent!.trim() === "页内")!);
    expect(clearHits).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByLabelText("全文搜索"), { target: { value: "att" } });
    expect(container.querySelector(".rd-search-panel")).toBeNull();   // 当前 fts.searchHits null 且未 searching
  });

  test("全文命中：同页块 60ms 后滚动定位 + flash 高亮（2.5s 自清）；跨页命中换页 + pendingBid + 切文本视图", async () => {
    vi.useFakeTimers();
    setupHooks({
      fts: {
        searchHits: [
          { chunk_id: "c1", page: 0, section_path: "1 引言", snippet: "att 命中", score: 1, block_ids: ["b1"] },
          { chunk_id: "c2", page: 2, section_path: "", snippet: "跨页命中", score: 0.8, block_ids: ["b9"] },
          { chunk_id: "c3", page: 0, section_path: "", snippet: "无块编号", score: 0.5, block_ids: [] },
        ],
      },
    });
    const { container } = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    fireEvent.click([...container.querySelectorAll("button")].find((b) => b.textContent!.trim() === "页内")!);
    fireEvent.change(screen.getByLabelText("全文搜索"), { target: { value: "att" } });
    const panel = container.querySelector(".rd-search-panel")!;
    expect(panel).toBeTruthy();
    const hits = [...panel.querySelectorAll(".rd-hit")] as HTMLElement[];
    expect(hits.length).toBe(3);

    // 同页命中：60ms 后 scrollIntoView + flash
    fireEvent.click(hits[0]);
    expect(scrollIntoViewSpy).not.toHaveBeenCalled();
    await act(async () => { vi.advanceTimersByTime(80); });
    expect(scrollIntoViewSpy).toHaveBeenCalledWith({ block: "center", behavior: "smooth" });
    expect(blockEl(container, "b1")!.classList.contains("flash")).toBe(true);
    await act(async () => { vi.advanceTimersByTime(2600); });
    expect(blockEl(container, "b1")!.classList.contains("flash")).toBe(false);

    // 跨页命中：换页 + pendingBid；当前已在文本视图 → 不再 setView
    fireEvent.click(hits[1]);
    const bjValue = (hooks.blockJump as unknown as {
      mock: { results: Array<{ value: { setPendingBid: ReturnType<typeof vi.fn> } }> };
    }).mock.results[0].value;
    const docirState = (hooks.docir as unknown as { mock: { results: Array<{ value: Record<string, unknown> }> } }).mock.results[0].value;
    expect(bjValue.setPendingBid).toHaveBeenCalledWith("b9");
    expect(docirState.setPage).toHaveBeenCalledWith(3);

    // 无 block_ids：只换页（若跨页），不设 pendingBid
    fireEvent.click(hits[2]);
    expect(bjValue.setPendingBid).toHaveBeenCalledTimes(1);
  });

  test("pdf 视图点跨页全文命中：自动切到文本视图并设置 pendingBid；同页命中不换页不切视图", () => {
    const bj = { setPendingBid: vi.fn() };
    setupHooks({
      bj,
      fts: {
        searchHits: [
          { chunk_id: "c1", page: 2, section_path: "", snippet: "跨页", score: 1, block_ids: ["b9"] },
        ],
      },
    });
    const { container } = renderView();
    fireEvent.click([...container.querySelectorAll("button")].find((b) => b.textContent!.trim() === "页内")!);
    fireEvent.change(screen.getByLabelText("全文搜索"), { target: { value: "跨页" } });
    fireEvent.click(container.querySelector(".rd-hit")!);
    expect(bj.setPendingBid).toHaveBeenCalledWith("b9");
    // 切到文本视图：block-items 渲染
    expect(container.querySelectorAll(".block-item").length).toBe(4);
  });
});

describe("References / 含金量 / 页面跳转", () => {
  test("文本视图 References 可见且按 index 排序；含金量懒加载后渲染并支持隐藏凑数", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      if (String(url).includes("/ref-quality")) {
        return {
          ok: true,
          json: async () => ({
            qualities: {
              1: { cls: "perfunctory", intent: "uses", weight: 0.1, mention_count: 1, examples: ["凑数引句"] },
              2: { cls: "substantive", intent: "compares", weight: 0.9, mention_count: 2, examples: ["实质引句"] },
            },
          }),
        };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    });
    const { container } = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p1/ref-quality`));
    await waitFor(() => expect(container.querySelectorAll(".rd-ref-row").length).toBe(2));
    const rows = [...container.querySelectorAll(".rd-ref-row")];
    expect(rows.map((r) => r.getAttribute("data-refidx"))).toEqual(["1", "2"]);   // 已按 index 排序
    expect(container.querySelector(".rd-ref-sum")!.textContent).toMatch(/实质\s*1\s*·\s*背景\s*0\s*·\s*凑数\s*1/);
    // 隐藏凑数
    fireEvent.click(container.querySelector(".rd-chip-btn")!);
    expect([...container.querySelectorAll(".rd-ref-row")].map((r) => r.getAttribute("data-refidx")))
      .toEqual(["2"]);
    // References 跳转：点击条目 → rn.jumpFromRef(index)
    fireEvent.click(container.querySelector(".rd-ref-row")!);
    const rnOpts = captured.rnOpts as { jumpFromRef?: ReturnType<typeof vi.fn> };
    const rnValue = (hooks.refNav as unknown as { mock: { results: Array<{ value: { jumpFromRef: ReturnType<typeof vi.fn>; setRefsOpen: ReturnType<typeof vi.fn> } }> } }).mock.results[0].value;
    void rnOpts;
    expect(rnValue.jumpFromRef).toHaveBeenCalledWith(2);
    // 展开/收起 References 手风琴回调 setRefsOpen updater
    fireEvent.click(container.querySelector(".rd-acc-toggle")!);
    expect(rnValue.setRefsOpen).toHaveBeenCalledTimes(1);
  });

  test("TOC 章节导航：activeToc 按滚动章节（text 视图 activeSectionId）或页码反推；上一章/下一章调 gotoSection", () => {
    const gotoSection = vi.fn();
    setupHooks({ bj: { gotoSection } });
    const { container, unmount } = renderView();
    // pdf 视图：页 1 → toc 中 page<=0 的最后一条 = 1.1 背景
    const navBtns = () => [...container.querySelectorAll(".rd-chapter-nav button")] as HTMLButtonElement[];
    expect(navBtns().length).toBe(2);
    fireEvent.click(navBtns()[0]);
    expect(gotoSection).toHaveBeenLastCalledWith(OUTLINE.toc[0]);
    fireEvent.click(navBtns()[1]);
    expect(gotoSection).toHaveBeenLastCalledWith(OUTLINE.toc[2]);
    unmount();

    // text 视图 activeSectionId=s1 → 当前 = 1 引言（首章 → 上一章禁用）
    setupHooks({ bj: { gotoSection }, ps: { activeSectionId: "s1" } });
    const v2 = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    const btns2 = [...v2.container.querySelectorAll(".rd-chapter-nav button")] as HTMLButtonElement[];
    expect(btns2[0].disabled).toBe(true);
    expect(btns2[1].disabled).toBe(false);
  });

  test("pdf-bilingual 翻页：bi-next-page → setPage + 锚定首块（focusBbox + flash）；focusBbox 驱动 PdfScroller.scrollToPage", async () => {
    setupHooks();
    const { container, rerender } = renderView();
    fireEvent.click(screen.getByTestId("view-pdf-bilingual"));
    expect(pdfMocks.scroller).toMatchObject({ paperId: "p1", page: 1, totalPages: 10 });
    fireEvent.click(screen.getByTestId("bi-next-page"));
    const docirState = (hooks.docir as unknown as { mock: { results: Array<{ value: Record<string, unknown> }> } }).mock.results[0].value;
    expect(docirState.setPage).toHaveBeenCalledWith(2);
    // 模拟父层完成换页（page=2 loadedPage=2）重新渲染：锚定首块 b1.bbox
    const s2 = setupHooks({ docir: { page: 2, loadedPage: 2 } });
    rerender(
      <IslandProvider><ReaderView /><Toast /></IslandProvider>,
    );
    // 上一行的 rerender 沿用 hooks 当前返回值（setupHooks 已替换 hooks.docir → page=2）
    expect((s2.docirState.setPage as ReturnType<typeof vi.fn>)).toBeTruthy();
    await waitFor(() => expect(pdfMocks.scrollToPage).toHaveBeenCalledWith(2, { bbox: [0.1, 0.2, 0.9, 0.4] }));
    expect(pdfMocks.scroller!.bbox).toEqual([0.1, 0.2, 0.9, 0.4]);
    expect(container.querySelector(".rd-bi-block.flash")).toBeTruthy();
  });

  test("URL 深链：?page= 传给 useDocir 并同步回当前页；bbox 参数用于聚焦匹配块；非法 bbox 忽略", () => {
    nav.search = "page=2&bbox=0.1,0.2,0.9,0.8";
    window.history.replaceState(null, "", "/reader/p1?page=2&bbox=0.1,0.2,0.9,0.8");
    let replaceSpy = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setupHooks();
    const { container, unmount } = renderView();
    expect(captured.docirArgs).toEqual(["p1", 2, expect.any(Function)]);
    // 当前 page=1 与 window.location 的 page=2 不一致 → replaceState 同步到 page=1
    expect(replaceSpy).toHaveBeenCalled();
    const calledUrl = String(replaceSpy.mock.calls[0][2]);
    expect(calledUrl).toContain("page=1");
    fireEvent.click(screen.getByTestId("view-text"));
    expect(blockEl(container, "b1")!.classList.contains("rd-focus")).toBe(true);   // bbox[1]=0.2 匹配
    expect(blockEl(container, "b3")!.classList.contains("rd-focus")).toBe(false);
    unmount();
    replaceSpy.mockRestore();

    nav.search = "page=1&bbox=1,2,3";
    window.history.replaceState(null, "", "/reader/p1?page=1&bbox=1,2,3");
    replaceSpy = vi.spyOn(window.history, "replaceState").mockImplementation(() => {});
    setupHooks();
    const v2 = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    expect(v2.container.querySelector(".rd-focus")).toBeNull();
    expect(replaceSpy).not.toHaveBeenCalled();   // URL page 已是 1
    replaceSpy.mockRestore();
  });

  test("j/k 块导航：按视口中心找最近块并向下滚动 + flash；无面板/无块时不抛", () => {
    setupHooks();
    const { container } = renderView();
    // pdf 视图无 text pane → stepBlock 提前返回
    const shortcut = captured.shortcutOpts as { stepBlock: (d: 1 | -1) => void };
    expect(() => shortcut.stepBlock(1)).not.toThrow();
    // text 视图：渲染真实块元素（getBoundingClientRect 全 0 → cur=0 → next=1）
    fireEvent.click(screen.getByTestId("view-text"));
    const scrollSpy = Element.prototype.scrollIntoView as unknown as ReturnType<typeof vi.fn>;
    scrollSpy.mockClear();
    act(() => { shortcut.stepBlock(1); });
    expect(scrollSpy).toHaveBeenCalledWith({ block: "center", behavior: "smooth" });
    expect(blockEl(container, "b2")!.classList.contains("flash")).toBe(true);
    act(() => { shortcut.stepBlock(-1); });
    expect(blockEl(container, "b1")!.classList.contains("flash")).toBe(true);
  });
});

describe("浮层、沉浸目录、侧栏与通知", () => {
  test("划词浮窗/悬停翻译/确认框集成与各自回调；侧栏开关收起；沉浸态浮动目录开合", async () => {
    setupHooks({
      sel: { sel: { x: 10, y: 20, text: "hello", context: "ctx", blockId: "b1" } },
      tr: { hoverTrans: { x: 100, y: 100, bid: "b1" } },
      confirm: { confirmState: { title: "确认删除？", desc: "不可恢复" } },
    });
    const { container } = renderView();
    // 划词浮窗
    const pop = container.querySelector(".rd-pop")!;
    expect(pop).toBeTruthy();
    fireEvent.click(pop.querySelector(".icon-btn")!);
    const selValue = (hooks.selection as unknown as { mock: { results: Array<{ value: { setSel: ReturnType<typeof vi.fn>; onTextMouseUp: ReturnType<typeof vi.fn> } }> } }).mock.results[0].value;
    expect(selValue.setSel).toHaveBeenCalledWith(null);
    // 悬停翻译浮窗
    const hoverPop = container.querySelector(".rd-hover-pop")!;
    expect(hoverPop.textContent).toContain("悬停翻译（b1）");
    fireEvent.click(hoverPop.querySelector(".icon-btn")!);
    const trValue = (hooks.translate as unknown as { mock: { results: Array<{ value: { setHoverTrans: ReturnType<typeof vi.fn>; hoverTrans: unknown } }> } }).mock.results[0].value;
    expect(trValue.setHoverTrans).toHaveBeenCalledWith(null);
    // 确认框（ConfirmHost 受控）
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("确认删除？");
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    const confirmValue = (hooks.confirm as unknown as { mock: { results: Array<{ value: { settleConfirm: ReturnType<typeof vi.fn> } }> } }).mock.results[0].value;
    expect(confirmValue.settleConfirm).toHaveBeenCalledWith(false);

    // 侧栏收起
    fireEvent.click(screen.getByTestId("side-toggle"));
    expect(container.querySelector("aside.rd-side")!.classList.contains("closed")).toBe(true);
    expect(container.querySelector(".rd-layout")!.classList.contains("with-side")).toBe(false);
    // 让 SelectionPopup 的划词翻译 fetch 回调在 act 内落定
    await act(async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); });
  });

  test("沉浸态：ImmersiveToc 浮动目录按钮与抽屉；点目录项跳转并关抽屉", () => {
    shell.immersive = true;
    const gotoSection = vi.fn();
    setupHooks({ bj: { gotoSection } });
    const { container } = renderView();
    const float = screen.getByTestId("toc-float");
    expect(float.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(float);
    expect(float.getAttribute("aria-expanded")).toBe("true");
    expect(container.querySelector(".toc-drawer")!.classList.contains("open")).toBe(true);
    expect(container.querySelector(".toc-drawer-mask")).toBeTruthy();
    const drawerItems = [...container.querySelectorAll(".toc-drawer .toc-item")];
    expect(drawerItems.length).toBe(3);
    fireEvent.click(drawerItems[0]);
    expect(gotoSection).toHaveBeenCalledWith(OUTLINE.toc[0]);
    // closeDrawer → 关闭
    expect(container.querySelector(".toc-drawer")!.classList.contains("open")).toBe(false);
  });

  test("toast：showToast 显示并在 3s 自清；连续提示会重置计时", () => {
    vi.useFakeTimers();
    setupHooks();
    const { container } = renderView();
    const showToast = (captured.rnOpts as { showToast: (m: string) => void }).showToast;
    act(() => { showToast("续读恢复提示"); });
    expect(container.querySelector(".rd-toast")!.textContent).toBe("续读恢复提示");
    act(() => { vi.advanceTimersByTime(2000); });
    act(() => { showToast("第二条提示"); });
    act(() => { vi.advanceTimersByTime(2000); });
    expect(container.querySelector(".rd-toast")!.textContent).toBe("第二条提示");   // 计时已重置
    act(() => { vi.advanceTimersByTime(1000); });
    expect(container.querySelector(".rd-toast")).toBeNull();
  });
});

describe("翻译与导出", () => {
  test("翻译动作装配：翻页/全文/悬停开关/停止整篇/语言切换写 manual 标记/中文论文自动定向", () => {
    shell.immersive = false;
    setupHooks();
    const { container } = renderView();
    fireEvent.click(screen.getByTestId("view-text"));
    const trValue = (hooks.translate as unknown as {
      mock: { results: Array<{ value: Record<string, ReturnType<typeof vi.fn> & { mock: unknown }> }> };
    }).mock.results[0].value;
    fireEvent.click(screen.getByRole("button", { name: /翻译本页/ }));
    expect(trValue.translatePage).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "翻译全文" }));
    expect(trValue.translateAll).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: /悬停即译/ }));
    expect(trValue.toggleAutoHover).toHaveBeenCalledTimes(1);
    // 语言切换：写 manual 标记并 setTransLang
    fireEvent.click(screen.getByTestId("trans-lang-en"));
    expect(window.localStorage.getItem("trans_lang_manual")).toBe("1");
    expect(trValue.setTransLang).toHaveBeenCalledWith("en");

    // 中文论文自动切换方向：onPaperLoaded 收到中文标题且无 manual 标记 → setTransLang updater 返回 "en"
    const onPaperLoaded = (captured.docirArgs as unknown[])[2] as (p: Paper) => void;
    window.localStorage.removeItem("trans_lang_manual");
    trValue.setTransLang.mockClear();
    onPaperLoaded(paperOf({ title: "中文论文标题" }));
    const updater = trValue.setTransLang.mock.calls[0][0] as (cur: string) => string;
    expect(updater("zh")).toBe("en");
    // 有 manual 标记：保持当前
    window.localStorage.setItem("trans_lang_manual", "1");
    trValue.setTransLang.mockClear();
    onPaperLoaded(paperOf({ title: "中文论文标题" }));
    expect((trValue.setTransLang.mock.calls[0][0] as (c: string) => string)("zh")).toBe("zh");
    // 英文标题：保持当前
    window.localStorage.removeItem("trans_lang_manual");
    trValue.setTransLang.mockClear();
    onPaperLoaded(paperOf({ title: "English Title" }));
    expect((trValue.setTransLang.mock.calls[0][0] as (c: string) => string)("zh")).toBe("zh");
    expect(container.querySelector(".toolbar")).toBeTruthy();
  });

  test("导出 Markdown：未全译先确认（取消则不下载）；确认后拉全文、拼装、触发下载与成功提示", async () => {
    const askConfirm = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    setupHooks({ confirm: { askConfirm } });
    fetchMock.mockImplementation(async (url: string) => {
      if (String(url).includes("/docir")) {
        return {
          ok: true,
          json: async () => ({
            blocks: [
              { id: "b1", type: "paragraph", text: "段落一", page: 1, bbox: [], section_path: "" },
              { id: "b2", type: "heading", text: "标题二", page: 1, bbox: [], section_path: "" },
            ],
            tables: [],
          }),
        };
      }
      return { ok: true, json: async () => ({ qualities: {} }) };
    });
    const { container } = renderView();
    const openExport = () => {
      fireEvent.click(screen.getByTestId("reader-more"));
      fireEvent.click(screen.getByRole("menuitem", { name: "导出 MD" }));
    };
    // 第一次：确认返回 false → 不生成下载
    openExport();
    await waitFor(() => expect(askConfirm).toHaveBeenCalledTimes(1));
    expect(askConfirm).toHaveBeenCalledWith({
      title: "导出中英对照", desc: "已译 1/2 块——未译块将仅导出原文。继续？", confirmLabel: "继续",
    });
    expect(anchorClick).not.toHaveBeenCalled();
    expect(createURL).not.toHaveBeenCalled();

    // 第二次：确认为 true → 下载 + 成功 toast
    await waitFor(() => expect(container.querySelector("[data-testid='reader-more']")!.getAttribute("aria-expanded")).toBe("false"));
    openExport();
    await waitFor(() => expect(createURL).toHaveBeenCalledTimes(1));
    expect(anchorClick).toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledWith(`${API}/api/papers/p1/docir`, { cache: "no-store" });
    const dl = document.querySelector("a") as HTMLAnchorElement | null;
    void dl;
    await waitFor(() => expect(container.querySelector(".toast-title")!.textContent).toBe("已导出 Markdown"));
    expect(container.querySelector(".toast-detail")!.textContent).toBe("已译 1/2 块");
  });

  test("导出 HTML：全部已译无需确认；导出中菜单项禁用显示「导出中…」；拉取失败提示错误", async () => {
    const tr = { b1: { text: "译一", format_ok: true }, b2: { text: "译二", format_ok: true } };
    setupHooks({ tr: { trans: tr } });
    let resolveFetch: (v: unknown) => void = () => {};
    fetchMock.mockImplementationOnce((url: string) => {
      if (String(url).includes("/docir")) {
        return new Promise((res) => { resolveFetch = res; });
      }
      return Promise.resolve({ ok: true, json: async () => ({ qualities: {} }) });
    });
    const { container } = renderView();
    fireEvent.click(screen.getByTestId("reader-more"));
    fireEvent.click(screen.getByRole("menuitem", { name: "导出 HTML" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    // 导出中：菜单重开时导出项禁用显示导出中…
    fireEvent.click(screen.getByTestId("reader-more"));
    const items = [...screen.getByTestId("reader-more-pop").querySelectorAll("[role='menuitem']")] as HTMLButtonElement[];
    expect(items[0].disabled).toBe(true);
    expect(items[0].textContent).toBe("导出中…");
    fireEvent.click(screen.getByTestId("reader-more"));
    // 完成请求：全部已译 → 直接下载；不调用 askConfirm
    await act(async () => {
      resolveFetch({
        ok: true,
        json: async () => ({
          blocks: [
            { id: "b1", type: "paragraph", text: "段落一", page: 1, bbox: [], section_path: "" },
            { id: "b2", type: "heading", text: "标题二", page: 1, bbox: [], section_path: "" },
          ],
          tables: [],
        }),
      });
      await Promise.resolve();
    });
    await waitFor(() => expect(container.querySelector(".toast-title")!.textContent).toBe("已导出 HTML"));
    expect(createURL).toHaveBeenCalled();
    const confirmValue = (hooks.confirm as unknown as { mock: { results: Array<{ value: { askConfirm: ReturnType<typeof vi.fn> } }> } }).mock.results[0].value;
    expect(confirmValue.askConfirm).not.toHaveBeenCalled();
    expect(anchorClick).toHaveBeenCalled();
    anchorClick.mockClear();
    // 下载失败（docir 非 2xx）→ 错误 toast
    fetchMock.mockImplementationOnce(async () => ({ ok: false, status: 500, json: async () => ({}) }));
    fireEvent.click(screen.getByTestId("reader-more"));
    fireEvent.click(screen.getByRole("menuitem", { name: "导出 MD" }));
    await waitFor(() => expect(container.querySelector(".toast-title")!.textContent).toBe("导出失败"));
    expect(container.querySelector(".toast-detail")!.textContent).toBe("HTTP 500");
    expect(anchorClick).not.toHaveBeenCalled();
  });

  test("服务端导出 PDF：原位/双语成功（溢出补遗提示）、非 2xx 与网络异常分别提示错误", async () => {
    setupHooks();
    fetchMock.mockImplementation(async (url: string) => {
      if (String(url).includes("/export?")) {
        return {
          ok: true, blob: async () => new Blob(["pdf"]),
          headers: { get: (k: string) => (k === "X-Export-Overflow" ? "3" : null) },
        };
      }
      return { ok: true, json: async () => ({ qualities: {} }) };
    });
    const { container } = renderView();
    const openExport = (name: string) => {
      fireEvent.click(screen.getByTestId("reader-more"));
      fireEvent.click(screen.getByRole("menuitem", { name }));
    };
    openExport("导出 PDF（原位）");
    await waitFor(() => expect(container.querySelector(".toast-title")!.textContent)
      .toBe("已导出 PDF（原位替换）"));
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/api/papers/p1/export?fmt=pdf&target_lang=zh&mode=academic&layout=overlay`,
    );
    expect(container.querySelector(".toast-detail")!.textContent).toBe("3 块进补遗页");
    expect(createURL).toHaveBeenCalled();
    expect(anchorClick).toHaveBeenCalled();
    const a = document.querySelector("a[download]") as HTMLAnchorElement | null;
    void a;

    // 双语：无溢出 → detail 为空
    fetchMock.mockImplementationOnce(async () => ({
      ok: true, blob: async () => new Blob(["pdf"]),
      headers: { get: () => null },
    }));
    openExport("导出 PDF（双语）");
    await waitFor(() => expect(container.querySelector(".toast-title")!.textContent)
      .toBe("已导出 PDF（双语对照）"));
    expect(container.querySelector(".toast-detail")).toBeNull();

    // 非 2xx：detail 取响应 json.detail
    fetchMock.mockImplementationOnce(async () => ({
      ok: false, status: 422, statusText: "Unprocessable", json: async () => ({ detail: "not translated" }),
    }));
    openExport("导出 PDF（原位）");
    await waitFor(() => expect(container.querySelector(".toast-title")!.textContent).toBe("PDF 导出失败"));
    expect(container.querySelector(".toast-detail")!.textContent).toBe("not translated");

    // 网络异常（fetch 抛错）→ catch 分支提示 message
    fetchMock.mockImplementationOnce(async () => { throw new Error("network down"); });
    openExport("导出 PDF（双语）");
    await waitFor(() => expect(container.querySelector(".toast-detail")!.textContent).toBe("network down"));
  });
});
