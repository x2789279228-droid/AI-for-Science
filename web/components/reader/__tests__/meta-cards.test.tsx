/**
 * components/reader/MetaCards.tsx：解析报告 / 文献信息 / 划词翻译浮窗。
 * 覆盖：QualityPanel 指标缺省与齐全、参考文献行开关、峰值内存进度条达标/超预算、扫描页/批切兜底/附录提示、
 * 重新解析按钮（提交中禁用、成功 reload、失败经岛发错误 toast）；PaperMetaCard meta_source 映射、
 * 作者/venue/年份/arXiv/DOI 标签、摘要展开（点击与键盘）；SelectionPopup 加载→译文（公式经 InlineMathText）
 * + 术语命中、失败/空结果回落「（翻译不可用）」、加入术语表成功/失败、复制原文成功/失败、划线按钮与忙态、
 * 竞态只接受最新选择、卸载作废在途响应、关闭回调。
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { PaperMetaCard, QualityPanel, SelectionPopup } from "../MetaCards";
import { IslandProvider } from "@/lib/island";
import Toast from "@/components/ui/Toast";
import { API } from "@/lib/api";
import type { DocIRMeta } from "@/features/reader/docir-types";

const apiMocks = vi.hoisted(() => ({ reparsePaper: vi.fn() }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, reparsePaper: apiMocks.reparsePaper };
});

const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  apiMocks.reparsePaper.mockReset();
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
});

const metaOf = (over: Partial<DocIRMeta> = {}): DocIRMeta => ({
  title: "论文", arxiv_id: "", page_count: 10, ...over,
});

const jsonResp = (body: unknown, ok = true) => ({
  ok, status: ok ? 200 : 400,
  json: async () => body,
});

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

describe("QualityPanel", () => {
  test("缺省字段：引擎回落 pymupdf、其余显示 -/0/无参考文献/0%；无 paperId 不出重新解析按钮", () => {
    const { container } = render(<QualityPanel meta={metaOf()} />);
    const rows = [...container.querySelectorAll(".rd-q-row")].map((r) => [
      r.querySelector(".rd-q-row > .kv")!.textContent,
      r.querySelector(".rd-q-val")!.textContent,
    ]);
    expect(rows).toEqual([
      ["解析引擎", "pymupdf"],
      ["路由模式", "-"],
      ["综合质量分", "-"],
      ["文本覆盖率", "-"],
      ["标题层级深度", "-"],
      ["公式识别数", "0"],
      ["表格数", "0"],
      ["参考文献解析率", "无参考文献"],
      ["扫描页占比", "0%"],
    ]);
    expect(container.querySelector(".rd-q-reparse")).toBeNull();
    expect(container.querySelector(".rd-mem-bar")).toBeNull();
    expect(container.querySelector(".rd-warn-note")).toBeNull();
    expect(container.querySelector(".rd-note-row")).toBeNull();
  });

  test("齐全字段：百分比四舍五入、showRefs=false 隐藏参考文献行、内存条达标（<2GB）与附录/扫描/批切兜底提示", () => {
    const meta = metaOf({
      parse_engine: "mineru", route_mode: "chunked", parse_quality: 0.876,
      quality: {
        text_coverage: 0.99, toc_depth: 3, formula_count: 12, table_count: 4,
        reference_parse_rate: 0.5, scanned_ratio: 0.1,
      },
      parse_memory: { peak_mb: 1500, samples: 5 },
      scanned: true,
      fallback_segments: [
        { start: 0, end: 3, reason: "too_long" },
        { start: 4, end: 5, reason: "too_long" },
      ],
      appendix: { start_page: 2, sections: ["A", "B"] },
    });
    const { container } = render(<QualityPanel meta={meta} paperId="p1" />);
    const q = (k: string) => {
      const row = [...container.querySelectorAll(".rd-q-row")]
        .find((r) => r.querySelector(".rd-q-row > .kv")!.textContent === k);
      return row?.querySelector(".rd-q-val")?.textContent;
    };
    expect(q("解析引擎")).toBe("mineru");
    expect(q("路由模式")).toBe("chunked");
    expect(q("综合质量分")).toBe("88%");
    expect(q("文本覆盖率")).toBe("99%");
    expect(q("标题层级深度")).toBe("3");
    expect(q("公式识别数")).toBe("12");
    expect(q("表格数")).toBe("4");
    expect(q("参考文献解析率")).toBe("50%");
    expect(q("扫描页占比")).toBe("10%");
    expect(q("解析峰值内存")).toBe("1500 MB（5 采样点）");
    const fill = container.querySelector(".rd-mem-bar > div")!;
    expect(fill.classList.contains("rd-fill-ok")).toBe(true);
    expect(fill.getAttribute("style")).toContain("width: 73%");
    expect(container.querySelector(".rd-mem-note")!.textContent)
      .toContain("相对 2GB 预算占用（长文档约束 <2GB，达标）");
    const warns = [...container.querySelectorAll(".rd-warn-note")].map((p) => p.textContent);
    expect(warns[0]).toContain("本文档含扫描/OCR 识别页");
    expect(warns[1]).toContain("批切页解析中 2 段走 PyMuPDF 兜底");
    expect(warns[1]).toContain("（p1-3、p5-5）");
    expect(container.querySelector(".rd-note-row")!.textContent)
      .toBe("附录：2 节（起 p3）");
    expect(container.querySelector(".rd-q-reparse")).toBeTruthy();

    // showRefs=false：不渲染参考文献解析率行
    const v2 = render(<QualityPanel meta={meta} showRefs={false} />);
    expect(v2.container.textContent).not.toContain("参考文献解析率");
  });

  test("峰值内存超 2GB：进度条封顶 100%、警示色与「已超预算」文案", () => {
    const { container } = render(
      <QualityPanel meta={metaOf({ parse_memory: { peak_mb: 3000, samples: 2 } })} />,
    );
    const fill = container.querySelector(".rd-mem-bar > div")!;
    expect(fill.classList.contains("rd-fill-warn")).toBe(true);
    expect(fill.getAttribute("style")).toContain("width: 100%");
    expect(container.querySelector(".rd-mem-note")!.textContent).toContain("已超预算");
  });

  test("重新解析：提交中按钮禁用显示「已提交…」，成功调用 reparsePaper 并 reload", async () => {
    const reload = vi.fn();
    const locDesc = Object.getOwnPropertyDescriptor(window, "location");
    Object.defineProperty(window, "location", { configurable: true, value: { reload } });
    try {
      const d = deferred<{ paper_id: string; job_id: string }>();
      apiMocks.reparsePaper.mockReturnValueOnce(d.promise);
      const { container } = render(<QualityPanel meta={metaOf()} paperId="p1" />);
      const btn = container.querySelector(".rd-q-reparse") as HTMLButtonElement;
      expect(btn.textContent).toBe("重新解析");
      fireEvent.click(btn);
      expect(btn.disabled).toBe(true);
      await waitFor(() => expect(apiMocks.reparsePaper).toHaveBeenCalledWith("p1"));
      expect(btn.textContent).toBe("已提交…");
      await act(async () => { d.resolve({ paper_id: "p1", job_id: "j1" }); await d.promise; });
      await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    } finally {
      if (locDesc) Object.defineProperty(window, "location", locDesc);
    }
  });

  test("重新解析失败：经全局岛发「重新解析提交失败」错误 toast（带异常消息），按钮恢复可点", async () => {
    apiMocks.reparsePaper.mockRejectedValueOnce(new Error("backend down"));
    const { container } = render(
      <IslandProvider>
        <QualityPanel meta={metaOf()} paperId="p1" />
        <Toast />
      </IslandProvider>,
    );
    const btn = container.querySelector(".rd-q-reparse") as HTMLButtonElement;
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByText("重新解析提交失败")).toBeTruthy());
    expect(screen.getByText("backend down")).toBeTruthy();
    await waitFor(() => expect(btn.disabled).toBe(false));
    expect(btn.textContent).toBe("重新解析");
  });
});

describe("PaperMetaCard", () => {
  test("无作者 / 无 meta_source / 无摘要 / 无标签：仅标题与作者缺失提示", () => {
    const { container } = render(<PaperMetaCard meta={metaOf()} />);
    expect(container.querySelector("h2")!.textContent).toContain("文献信息");
    expect(container.querySelector(".rd-meta-source")).toBeNull();
    expect(container.querySelector(".rd-meta-authors")).toBeNull();
    expect(container.querySelector(".meta-authors .chip")).toBeNull();
    expect(container.querySelector(".muted")!.textContent)
      .toBe("作者信息未抽取到（扫描件或非标准版式可能缺失）。");
    expect(container.querySelector(".rd-meta-tags")).toBeNull();
    expect(container.querySelector(".rd-meta-abs-wrap")).toBeNull();
  });

  test("meta_source 映射：已知来源转人读标签、空串「未抽取」、未知原样输出", () => {
    const cases: Array<[string, string]> = [
      ["arxiv_api", "来源：arXiv API"], ["llm", "来源：LLM 抽取"], ["heuristic", "来源：启发式"],
      ["arxiv_api+llm", "来源：arXiv API + LLM"], ["engine", "来源：解析引擎"],
      ["", "来源：未抽取"], ["weird_source", "来源：weird_source"],
    ];
    for (const [src, label] of cases) {
      const v = render(<PaperMetaCard meta={metaOf({ meta_source: src })} />);
      expect(v.container.querySelector(".rd-meta-source")!.textContent).toBe(label);
      v.unmount();
    }
  });

  test("作者 + 标签：作者芯片带机构与 title；venue/年份/arXiv（去版本号链接）/DOI 链接", () => {
    const meta = metaOf({
      authors: [{ name: "张三", affiliation: "MIT" }, { name: "李四", affiliation: "" }],
      venue: "NeurIPS", year: 2024, doi: "10.1000/xyz",
    });
    const { container } = render(<PaperMetaCard meta={meta} arxivId="1706.03762v5" />);
    const authorChips = [...container.querySelectorAll(".meta-authors:not(.rd-meta-tags) .chip")];
    expect(authorChips.map((c) => c.textContent)).toEqual(["张三 · MIT", "李四"]);
    expect(authorChips.map((c) => c.getAttribute("title"))).toEqual(["MIT", null]);

    const tags = container.querySelector(".rd-meta-tags")!;
    const chips = [...tags.children].map((c) => [c.textContent, c.getAttribute("href")]);
    expect(chips).toEqual([
      ["NeurIPS", null], ["2024 年", null],
      ["arXiv:1706.03762", "https://arxiv.org/abs/1706.03762"],
      ["DOI", "https://doi.org/10.1000/xyz"],
    ]);
    expect([...tags.querySelectorAll("a")].every((a) =>
      a.getAttribute("target") === "_blank" && a.getAttribute("rel") === "noopener noreferrer"))
      .toBe(true);

    // 无任何标签字段 → 不渲染 tags 行
    const v2 = render(<PaperMetaCard meta={metaOf()} />);
    expect(v2.container.querySelector(".rd-meta-tags")).toBeNull();
  });

  test("摘要：默认折叠；点击与 Enter/Space 展开收起；其它键不响应", () => {
    const { container, getByRole } = render(
      <PaperMetaCard meta={metaOf({ abstract: "这是摘要正文。" })} />,
    );
    const toggle = getByRole("button", { name: /摘要/ });
    expect(toggle.getAttribute("role")).toBe("button");
    expect(toggle.getAttribute("tabIndex")).toBe("0");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(container.querySelector(".rd-meta-abs")).toBeNull();

    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(container.querySelector(".rd-meta-abs")!.textContent).toBe("这是摘要正文。");

    fireEvent.keyDown(toggle, { key: "Enter" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(container.querySelector(".rd-meta-abs")).toBeNull();

    const space = fireEvent.keyDown(toggle, { key: " " });
    expect(space).toBe(false);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    fireEvent.keyDown(toggle, { key: "a" });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
  });
});

describe("SelectionPopup", () => {
  const selOf = (over: Partial<NonNullable<Parameters<typeof SelectionPopup>[0]["sel"]>> = {}) => ({
    x: 100, y: 80, text: "hello", context: "上下文", blockId: "b1", bbox: [0, 0, 1, 1], ...over,
  });

  const popupProps = (over: Partial<Parameters<typeof SelectionPopup>[0]> = {}) => ({
    sel: selOf() as Parameters<typeof SelectionPopup>[0]["sel"],
    targetLang: "zh" as const,
    onClose: vi.fn(),
    ...over,
  });

  test("sel 为 null：不渲染", () => {
    const { container } = render(<SelectionPopup {...popupProps({ sel: null })} />);
    expect(container.firstChild).toBeNull();
  });

  test("加载→译文：请求 /api/translate/selection 带 text/context/target_lang；译文公式经 InlineMathText；术语命中行；定位夹取", async () => {
    const d = deferred<unknown>();
    fetchMock.mockReturnValueOnce(d.promise);
    const props = popupProps({ sel: selOf({ x: 100, y: 80 }) });
    const { container } = render(<SelectionPopup {...props} />);
    expect(container.querySelector(".rd-pop")!.getAttribute("style"))
      .toContain("left: 100px");
    expect(container.querySelector(".rd-pop")!.getAttribute("style"))
      .toContain("top: 92px");
    expect(container.querySelector(".rd-pop-src")!.textContent).toBe("原文：hello");
    expect(container.textContent).toContain("翻译中…");
    expect(container.querySelector(".rd-pop-tr")).toBeNull();

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(`${API}/api/translate/selection`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      text: "hello", context: "上下文", target_lang: "zh",
    });

    await act(async () => {
      d.resolve(jsonResp({
        translation: "译文含 $x^2$ 公式",
        term_hit: { term: "hello", translation: "你好" },
        ok: true,
      }));
      await d.promise;
    });
    await waitFor(() => expect(container.querySelector(".rd-pop-tr")).toBeTruthy());
    expect(container.querySelector(".rd-pop-tr .rd-inline-math .katex")).toBeTruthy();
    expect(container.querySelector(".rd-pop-tr")!.textContent).not.toContain("$");
    expect(container.querySelector(".rd-pop-term")!.textContent).toBe("术语表命中：hello → 你好");
    expect(container.textContent).not.toContain("翻译中…");
    expect(screen.getByRole("button", { name: "加入术语表" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "复制原文" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "划线" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "关闭划词翻译" }));
    expect(props.onClose).toHaveBeenCalledTimes(1);
  });

  test("超长原文截断到 80 字加省略号；弹窗 left 夹取到 innerWidth-360；targetLang=en 透传", async () => {
    fetchMock.mockResolvedValue(jsonResp({ translation: "done", ok: true }));
    const long = "a".repeat(100);
    const { container } = render(
      <SelectionPopup {...popupProps({ sel: selOf({ x: 1000, text: long }), targetLang: "en" })} />,
    );
    expect(container.querySelector(".rd-pop")!.getAttribute("style"))
      .toContain(`left: ${window.innerWidth - 360}px`);
    expect(container.querySelector(".rd-pop-src")!.textContent)
      .toBe(`原文：${"a".repeat(80)}…`);
    await waitFor(() => expect(container.querySelector(".rd-pop-tr")).toBeTruthy());
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(init.body as string).target_lang).toBe("en");
  });

  test("翻译失败（fetch 抛错）：显示「（翻译不可用）」，术语行不出，加入术语表禁用，复制原文仍可用", async () => {
    fetchMock.mockRejectedValueOnce(new Error("network"));
    const { container } = render(<SelectionPopup {...popupProps()} />);
    await waitFor(() => expect(container.querySelector(".rd-pop-tr")).toBeTruthy());
    expect(container.querySelector(".rd-pop-tr")!.textContent).toBe("（翻译不可用）");
    expect(container.querySelector(".rd-pop-term")).toBeNull();
    expect((screen.getByRole("button", { name: "加入术语表" }) as HTMLButtonElement).disabled)
      .toBe(true);
    expect((screen.getByRole("button", { name: "复制原文" }) as HTMLButtonElement).disabled)
      .toBe(false);
  });

  test("翻译接口非 2xx（translateSelection 返回空结果）：同样回落「（翻译不可用）」", async () => {
    fetchMock.mockResolvedValueOnce(jsonResp({}, false));
    const { container } = render(<SelectionPopup {...popupProps()} />);
    await waitFor(() => expect(container.querySelector(".rd-pop-tr")).toBeTruthy());
    expect(container.querySelector(".rd-pop-tr")!.textContent).toBe("（翻译不可用）");
  });

  test("加入术语表（有术语命中）：POST /api/terminology 写 term.translation，成功后按钮变「已加入」", async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResp({
        translation: "你好", term_hit: { term: "hello", translation: "你好" }, ok: true,
      }))
      .mockResolvedValueOnce(jsonResp({ terms: [] }));
    const { container } = render(<SelectionPopup {...popupProps()} />);
    await waitFor(() => expect(container.querySelector(".rd-pop-term")).toBeTruthy());
    const addBtn = screen.getByRole("button", { name: "加入术语表" });
    fireEvent.click(addBtn);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    const [url, init] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(url).toBe(`${API}/api/terminology`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ term: "hello", translation: "你好" });
    await waitFor(() => expect(addBtn.textContent).toContain("已加入"));
  });

  test("加入术语表（无术语命中）：term 取原文前 60 字、译文取结果；后端失败不显示「已加入」", async () => {
    const text = "b".repeat(80);
    fetchMock
      .mockResolvedValueOnce(jsonResp({ translation: "长文本译文", ok: true }))
      .mockResolvedValueOnce(jsonResp({ terms: [] }));
    const { container } = render(
      <SelectionPopup {...popupProps({ sel: selOf({ text }) })} />,
    );
    await waitFor(() => expect(container.querySelector(".rd-pop-tr")).toBeTruthy());
    const addBtn = screen.getByRole("button", { name: "加入术语表" });
    fireEvent.click(addBtn);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    const [, init] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({
      term: "b".repeat(60), translation: "长文本译文",
    });
    await waitFor(() => expect(addBtn.textContent).toContain("已加入"));

    // 失败路径：addTerm 非 2xx 抛错 → 按钮回到可点且不显示「已加入」
    fetchMock
      .mockResolvedValueOnce(jsonResp({ translation: "又一个译文", ok: true }))
      .mockResolvedValueOnce(jsonResp({ detail: "term too long" }, false));
    const v2 = render(<SelectionPopup {...popupProps()} />);
    await waitFor(() => expect(v2.container.querySelector(".rd-pop-tr")).toBeTruthy());
    const add2 = screen.getByRole("button", { name: "加入术语表" });
    fireEvent.click(add2);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    await waitFor(() => expect((add2 as HTMLButtonElement).disabled).toBe(false));
    expect(add2.textContent).toBe("加入术语表");
  });

  test("复制原文：成功写剪贴板并短暂显示「已复制」后恢复；失败不显示「已复制」", async () => {
    vi.useFakeTimers();
    fetchMock.mockResolvedValue(jsonResp({ translation: "你好", ok: true }));
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const { container } = render(<SelectionPopup {...popupProps({ sel: selOf({ text: "copy me" }) })} />);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(container.querySelector(".rd-pop-tr")).toBeTruthy();
    const copyBtn = screen.getByRole("button", { name: "复制原文" });
    fireEvent.click(copyBtn);
    await act(async () => { await Promise.resolve(); });
    expect(writeText).toHaveBeenCalledWith("copy me");
    expect(copyBtn.textContent).toContain("已复制");
    act(() => { vi.advanceTimersByTime(1500); });
    expect(copyBtn.textContent).toBe("复制原文");

    // 失败：剪贴板拒绝且无 execCommand → 保持「复制原文」
    writeText.mockRejectedValueOnce(new Error("denied"));
    fireEvent.click(copyBtn);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(copyBtn.textContent).toBe("复制原文");
    vi.useRealTimers();
  });

  test("划线按钮：仅传 onHighlight 时出现；highlightBusy 时禁用；点击回调", async () => {
    fetchMock.mockResolvedValue(jsonResp({ translation: "你好", ok: true }));
    const onHighlight = vi.fn();
    const { container, unmount } = render(
      <SelectionPopup {...popupProps({ onHighlight })} />,
    );
    await waitFor(() => expect(container.querySelector(".rd-pop-tr")).toBeTruthy());
    const hl = screen.getByRole("button", { name: "划线" }) as HTMLButtonElement;
    expect(hl.disabled).toBe(false);
    fireEvent.click(hl);
    expect(onHighlight).toHaveBeenCalledTimes(1);
    unmount();

    const v2 = render(<SelectionPopup {...popupProps({ onHighlight, highlightBusy: true })} />);
    await waitFor(() => expect(v2.container.querySelector(".rd-pop-tr")).toBeTruthy());
    expect((screen.getByRole("button", { name: "划线" }) as HTMLButtonElement).disabled).toBe(true);
  });

  test("竞态：换选择后慢的旧响应不得覆盖新结果；卸载后在途响应被作废", async () => {
    const dA = deferred<unknown>();
    const dB = deferred<unknown>();
    fetchMock.mockReturnValueOnce(dA.promise).mockReturnValueOnce(dB.promise);
    const props = popupProps({ sel: selOf({ text: "AAA" }) });
    const { container, rerender, unmount } = render(<SelectionPopup {...props} />);
    rerender(<SelectionPopup {...popupProps({ sel: selOf({ text: "BBB" }) })} />);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    await act(async () => { dB.resolve(jsonResp({ translation: "B结果", ok: true })); await dB.promise; });
    await waitFor(() => expect(container.querySelector(".rd-pop-tr")!.textContent).toBe("B结果"));

    await act(async () => { dA.resolve(jsonResp({ translation: "A结果", ok: true })); await dA.promise; });
    expect(container.querySelector(".rd-pop-tr")!.textContent).toBe("B结果");

    // 卸载后旧请求才返回：不抛错、不更新
    const dC = deferred<unknown>();
    fetchMock.mockReturnValueOnce(dC.promise);
    const v2 = render(<SelectionPopup {...popupProps()} />);
    v2.unmount();
    await act(async () => { dC.resolve(jsonResp({ translation: "C结果", ok: true })); await dC.promise; });
    unmount();
  });
});
