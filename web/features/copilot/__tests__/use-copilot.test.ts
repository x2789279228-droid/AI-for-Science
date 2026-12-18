/**
 * useCopilot 单测（质量审计补测：copilot 域此前无 hook 级测试）。
 * 钉住 R14 迁出契约（hook 头注释口径，断言行为而非实现）：
 * - ① 写作框架：runWriting 三重入参守卫（空 idea/未选论文/busy 防重入）；SSE 帧驱动——
 *   status 帧更新 writeNote、final 帧以后端整文落 writing 并报白名单统计、error 帧报
 *   「出错」；EOF 无终帧与请求整体抛错各自兜底文案并复位 busy；exportWriting 的
 *   md 直出 / html 转义 `<` 与 10s 延迟回收 blob（Safari/Firefox 下载兼容）。
 * - ② 数据可视化：viz 页懒拉数据集（离开再回且已有数据不重拉）；选中数据集自动
 *   预填 x=首列、y=数值列；uploadCsv/runChart 的守卫、请求体精确形状与文案。
 * - ③ 中→英翻译：空文本守卫、参数去首尾空白、ok=false 报交付失败原因、抛错报「出错」。
 * - ④ 拓扑图：空描述守卫、成功统计节点/边、guardrail 规则降级标注并暴露 dgGuardrail。
 * 网络层全部 mock（streamWriting 以脚本化回调驱动，不发真实 SSE）；定时器统一 fake
 * （覆盖导出的 10s blob 回收与导出下载的 anchor click 打桩，避免 jsdom 导航噪声）。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MockInstance } from "vitest";
import type { ChartOut, DatasetMeta, DiagramOut, Paper, WritingOut } from "@/lib/api";

const listPapersMock = vi.fn();
const streamWritingMock = vi.fn();
const datasetListMock = vi.fn();
const datasetUploadMock = vi.fn();
const buildChartMock = vi.fn();
const generateDiagramMock = vi.fn();
const zh2enMock = vi.fn();
const createObjectURLMock = vi.fn();
const revokeObjectURLMock = vi.fn();
let clickSpy!: MockInstance;

vi.mock("@/lib/api", () => ({
  buildChart: (...a: unknown[]) => buildChartMock(...a),
  datasetApi: {
    list: (...a: unknown[]) => datasetListMock(...a),
    upload: (...a: unknown[]) => datasetUploadMock(...a),
  },
  generateDiagram: (...a: unknown[]) => generateDiagramMock(...a),
  listPapers: (...a: unknown[]) => listPapersMock(...a),
  streamWriting: (...a: unknown[]) => streamWritingMock(...a),
  zh2enTranslate: (...a: unknown[]) => zh2enMock(...a),
}));

import { useCopilot } from "../useCopilot";

/** 与 lib/api/copilot.ts streamWriting 的 handlers 形状一致（手控帧用）。 */
interface WriteHandlers {
  status?: (d: { stage: string; note: string }) => void;
  final?: (d: WritingOut) => void;
  error?: (d: { message: string }) => void;
}

const paper = (id: string): Paper => ({
  id, title: `《${id}》`, arxiv_id: "", page_count: 1, supersedes: "",
  parsed: true, docir_path: "", created_at: 0,
});

const writingOut = (md = "# 标题\n\n正文 <x>"): WritingOut => ({
  outline: {}, sections: [],
  references: { used: [], unused_count: 2, whitelist_size: 5 },
  content_md: md, guardrails: [],
});

const ds = (over: Partial<DatasetMeta> & { id: string }): DatasetMeta => ({
  name: over.id, row_count: 10, created_at: 0,
  columns: [
    { name: "time", dtype: "string" },
    { name: "value", dtype: "number" },
    { name: "label", dtype: "string" },
  ],
  ...over,
});

const diagramOut = (guardrail?: string): DiagramOut => ({
  spec: {
    nodes: [{ id: "a", label: "A" }, { id: "b", label: "B" }, { id: "c", label: "C" }],
    edges: [{ from: "a", to: "b" }, { from: "b", to: "c", label: "调用" }],
  },
  sources: { mermaid: "", dot: "", tikz: "" },
  matplotlib: { ok: false },
  validation: {},
  ...({ guardrail }),   // hook 允许额外 guardrail 字段（规则降级标记），spread 不触发多余属性检查
});

/** 挂载并排空挂载 listPapers 的微任务链（fake timers 下不用 waitFor）。 */
async function mountCopilot(tab = "write") {
  const h = renderHook(({ t }: { t: string }) => useCopilot(t), { initialProps: { t: tab } });
  await act(async () => {});
  return h;
}

beforeEach(() => {
  vi.useFakeTimers();
  listPapersMock.mockReset();
  streamWritingMock.mockReset();
  datasetListMock.mockReset();
  datasetUploadMock.mockReset();
  buildChartMock.mockReset();
  generateDiagramMock.mockReset();
  zh2enMock.mockReset();
  createObjectURLMock.mockReset();
  revokeObjectURLMock.mockReset();
  listPapersMock.mockResolvedValue([]);
  datasetListMock.mockResolvedValue([]);   // viz 页挂载 effect 即拉数据集，需有默认返回
  createObjectURLMock.mockReturnValue("blob:mock");
  // jsdom 无 createObjectURL 且 anchor click 会触发「Not implemented: navigation」噪声——
  // 打桩静态方法与原型 click，顺带断言下载属性
  (URL as unknown as Record<string, unknown>).createObjectURL = createObjectURLMock;
  (URL as unknown as Record<string, unknown>).revokeObjectURL = revokeObjectURLMock;
  clickSpy = vi.spyOn(HTMLElement.prototype, "click").mockImplementation(() => {});
});

afterEach(() => {
  clickSpy.mockRestore();
  delete (URL as unknown as Record<string, unknown>).createObjectURL;
  delete (URL as unknown as Record<string, unknown>).revokeObjectURL;
  vi.useRealTimers();
});

describe("useCopilot 写作框架", () => {
  it("挂载即无参拉取论文列表；拉取失败静默不产生未处理拒绝", async () => {
    listPapersMock.mockResolvedValue([paper("p1"), paper("p2")]);
    const { result } = renderHook(() => useCopilot("write"));
    expect(listPapersMock).toHaveBeenCalledTimes(1);
    expect(listPapersMock.mock.calls[0]).toEqual([]);
    await act(async () => {});
    expect(result.current.papers.map((p) => p.id)).toEqual(["p1", "p2"]);

    listPapersMock.mockRejectedValue(new Error("HTTP 500"));
    renderHook(() => useCopilot("write"));
    await act(async () => {});   // .catch(() => {}) 吞掉：若外抛会在本轮报未处理拒绝
    expect(listPapersMock).toHaveBeenCalledTimes(2);
  });

  it("runWriting 三重守卫：空 idea、未选论文、busy 中均不发起写作流", async () => {
    const { result } = await mountCopilot();

    act(() => { result.current.setIdea("   "); });
    act(() => { result.current.runWriting(); });
    expect(streamWritingMock).not.toHaveBeenCalled();   // 空 idea

    act(() => { result.current.setIdea("一个想法"); });
    act(() => { result.current.runWriting(); });
    expect(streamWritingMock).not.toHaveBeenCalled();   // 未选论文

    let release!: () => void;
    streamWritingMock.mockImplementation(() => new Promise<void>((r) => { release = r; }));
    act(() => { result.current.setPicked(["p1"]); });   // 先落渲染，再发起（hook 闭包读上一次渲染的 picked）
    act(() => { result.current.runWriting(); });
    expect(streamWritingMock).toHaveBeenCalledTimes(1);
    expect(result.current.busy).toBe(true);

    act(() => { result.current.runWriting(); });        // busy 中再点 → 不重入
    expect(streamWritingMock).toHaveBeenCalledTimes(1);

    act(() => { release(); });
    await act(async () => {});                          // EOF 兜底复位 busy（断言见 EOF 用例）
    expect(result.current.busy).toBe(false);
  });

  it("写作流：status 帧驱动 writeNote，final 帧以后端整文落 writing 并报白名单统计", async () => {
    const out = writingOut();
    let on!: WriteHandlers;
    streamWritingMock.mockImplementation((_i: string, _p: string[], h: WriteHandlers) => {
      on = h;
      return new Promise<void>(() => {});   // 手控帧，不自然结束
    });
    const { result } = await mountCopilot();

    act(() => {
      result.current.setIdea("想法");
      result.current.setPicked(["p1", "p2"]);
    });
    act(() => { result.current.runWriting(); });   // 单独一拍：闭包需读到已渲染的 idea/picked
    expect(streamWritingMock).toHaveBeenCalledWith("想法", ["p1", "p2"], expect.anything());
    expect(result.current.writeNote).toBe("构建 References 白名单…");   // 发起即有进度文案
    expect(result.current.busy).toBe(true);

    act(() => { on.status?.({ stage: "outline", note: "列大纲中…" }); });
    expect(result.current.writeNote).toBe("列大纲中…");

    act(() => { on.final?.(out); });
    expect(result.current.writing).toEqual(out);
    expect(result.current.writeNote).toBe("完成：白名单 5 条 · 正文引用 0 条");
    expect(result.current.busy).toBe(false);
  });

  it("写作流 error 帧 → 「出错」并复位 busy；请求整体抛错 → 「请求失败」", async () => {
    let on!: WriteHandlers;
    streamWritingMock.mockImplementation((_i: string, _p: string[], h: WriteHandlers) => {
      on = h;
      return new Promise<void>(() => {});
    });
    const { result } = await mountCopilot();

    act(() => { result.current.setIdea("想法"); result.current.setPicked(["p1"]); });
    act(() => { result.current.runWriting(); });
    act(() => { on.error?.({ message: "白名单为空" }); });
    expect(result.current.writeNote).toBe("出错：白名单为空");
    expect(result.current.busy).toBe(false);
    expect(result.current.writing).toBeNull();

    streamWritingMock.mockReset();
    streamWritingMock.mockRejectedValue(new Error("net down"));
    act(() => { result.current.runWriting(); });   // busy 已复位，允许重试
    await act(async () => { await Promise.resolve(); });
    expect(result.current.writeNote).toBe("请求失败：Error: net down");
    expect(result.current.busy).toBe(false);
  });

  it("流正常结束但无终帧（断流）→ 「连接中断」兜底并复位 busy", async () => {
    streamWritingMock.mockResolvedValue(undefined);
    const { result } = await mountCopilot();

    act(() => { result.current.setIdea("想法"); result.current.setPicked(["p1"]); });
    await act(async () => {
      result.current.runWriting();
      await Promise.resolve();   // 让 .then 的 EOF 兜底在 act 作用域内落定
    });
    expect(result.current.writeNote).toBe("出错：连接中断，写作流未返回终态");
    expect(result.current.busy).toBe(false);
    expect(result.current.writing).toBeNull();
  });

  it("exportWriting：无结果不导出；md 直出 content_md；html 转义 < 且延迟回收 blob", async () => {
    const out = writingOut("# 标题\n\n正文 <x>");
    let on!: WriteHandlers;
    streamWritingMock.mockImplementation((_i: string, _p: string[], h: WriteHandlers) => {
      on = h;
      return new Promise<void>(() => {});
    });
    const { result } = await mountCopilot();

    act(() => { result.current.exportWriting("md"); });   // writing 为 null → 不导出
    expect(createObjectURLMock).not.toHaveBeenCalled();

    act(() => { result.current.setIdea("想法"); result.current.setPicked(["p1"]); });
    act(() => { result.current.runWriting(); });
    act(() => { on.final?.(out); });

    act(() => { result.current.exportWriting("md"); });
    expect(clickSpy).toHaveBeenCalledTimes(1);
    const a1 = clickSpy.mock.instances[0] as HTMLAnchorElement;
    expect(a1.download).toBe("draft.md");
    expect(a1.href).toBe("blob:mock");
    const blobMd = createObjectURLMock.mock.calls[0][0] as Blob;
    expect(blobMd.type).toBe("text/md;charset=utf-8");
    expect(await blobMd.text()).toBe("# 标题\n\n正文 <x>");   // md 不转义

    act(() => { result.current.exportWriting("html"); });
    const a2 = clickSpy.mock.instances[1] as HTMLAnchorElement;
    expect(a2.download).toBe("draft.html");
    const blobHtml = createObjectURLMock.mock.calls[1][0] as Blob;
    const html = await blobHtml.text();
    expect(html).toContain("<!doctype html>");
    expect(html).toContain("&lt;x>");                          // html 只转义 <

    expect(revokeObjectURLMock).not.toHaveBeenCalled();        // click 后不立即回收（下载兼容）
    vi.advanceTimersByTime(10_000);
    expect(revokeObjectURLMock).toHaveBeenCalledWith("blob:mock");
    expect(revokeObjectURLMock).toHaveBeenCalledTimes(2);
  });
});

describe("useCopilot 数据可视化", () => {
  it("数据集懒加载：进入 viz 页才拉取，已有数据不重复拉", async () => {
    datasetListMock.mockResolvedValue([ds({ id: "ds1" })]);
    const { result, rerender } = renderHook(
      ({ t }: { t: string }) => useCopilot(t), { initialProps: { t: "write" } });
    await act(async () => {});
    expect(datasetListMock).not.toHaveBeenCalled();   // 非 viz 页不拉

    rerender({ t: "viz" });
    expect(datasetListMock).toHaveBeenCalledTimes(1);
    await act(async () => {});
    expect(result.current.datasets.map((d) => d.id)).toEqual(["ds1"]);

    rerender({ t: "write" });
    rerender({ t: "viz" });
    expect(datasetListMock).toHaveBeenCalledTimes(1); // 已有数据不重复拉
  });

  it("选中数据集 → x 列取首列，y 列自动收集数值列", async () => {
    datasetListMock.mockResolvedValue([
      ds({
        id: "ds1",
        columns: [
          { name: "time", dtype: "string" },
          { name: "value", dtype: "number" },
          { name: "label", dtype: "string" },
          { name: "score", dtype: "number" },
        ],
      }),
    ]);
    const { result } = await mountCopilot("viz");

    expect(result.current.xCol).toBe("");
    act(() => { result.current.setDsId("ds1"); });
    expect(result.current.xCol).toBe("time");
    expect(result.current.yCols).toEqual(["value", "score"]);
  });

  it("uploadCsv：空文件不发；成功写 note、选中新集并重拉列表；失败写「上传失败」", async () => {
    datasetListMock.mockResolvedValue([]);
    const { result } = await mountCopilot("viz");
    expect(datasetListMock).toHaveBeenCalledTimes(1);   // viz 页挂载即拉

    await act(async () => { await result.current.uploadCsv(null); });
    expect(datasetUploadMock).not.toHaveBeenCalled();
    expect(result.current.vizNote).toBe("");

    datasetUploadMock.mockResolvedValue(ds({ id: "ds9", name: "表九", row_count: 42, note: "已去重" }));
    await act(async () => { await result.current.uploadCsv(new File(["a"], "t.csv")); });
    expect(result.current.vizNote).toBe("已上传 表九（42 行 · 已去重）");
    expect(result.current.dsId).toBe("ds9");
    expect(datasetListMock).toHaveBeenCalledTimes(2);   // 上传后重拉列表

    datasetUploadMock.mockRejectedValueOnce(new Error("列类型不支持"));
    await act(async () => { await result.current.uploadCsv(new File(["a"], "bad.csv")); });
    expect(result.current.vizNote).toBe("上传失败：Error: 列类型不支持");
    expect(result.current.dsId).toBe("ds9");            // 失败不改动选中
  });

  it("runChart：无数据集不发；成功以精确请求体落 chart；失败写「出错」", async () => {
    const out: ChartOut = { id: "c1", caption: "测试图", spec: { type: "line", title: "t" } };
    const { result } = await mountCopilot("viz");

    await act(async () => { await result.current.runChart(); });
    expect(buildChartMock).not.toHaveBeenCalled();      // 未选数据集

    act(() => {
      result.current.setDsId("ds1");
      result.current.setChartType("line");
      result.current.setXCol("time");
      result.current.setYCols(["v"]);
    });
    buildChartMock.mockResolvedValueOnce(out);
    await act(async () => { await result.current.runChart(); });
    expect(buildChartMock.mock.calls[0][0]).toEqual({
      dataset_id: "ds1", chart_type: "line", x: "time", y: ["v"],
    });
    expect(result.current.chart).toEqual(out);
    expect(result.current.vizNote).toBe("");

    buildChartMock.mockRejectedValueOnce(new Error("boom"));
    await act(async () => { await result.current.runChart(); });
    expect(result.current.vizNote).toBe("出错：Error: boom");
    expect(result.current.chart).toEqual(out);          // 旧图保留
  });
});

describe("useCopilot 翻译与拓扑图", () => {
  it("runTranslate：空文本不发；成功写译文报「完成」且参数去空白；ok=false 报交付失败原因；抛错报「出错」", async () => {
    const { result } = await mountCopilot();

    act(() => { result.current.setZhText("   "); });
    await act(async () => { await result.current.runTranslate(); });
    expect(zh2enMock).not.toHaveBeenCalled();           // 空文本守卫

    act(() => { result.current.setZhText("  强化学习  "); });
    zh2enMock.mockResolvedValueOnce({ translation: "reinforcement learning", ok: true });
    await act(async () => { await result.current.runTranslate(); });
    expect(zh2enMock).toHaveBeenCalledWith("强化学习");  // trim 后发参
    expect(result.current.enOut).toBe("reinforcement learning");
    expect(result.current.trNote).toBe("完成");

    zh2enMock.mockResolvedValueOnce({ translation: "", ok: false, reason: "额度用尽" });
    await act(async () => { await result.current.runTranslate(); });
    expect(result.current.trNote).toBe("未能交付：额度用尽");

    zh2enMock.mockRejectedValueOnce(new Error("超时"));
    await act(async () => { await result.current.runTranslate(); });
    expect(result.current.trNote).toBe("出错：Error: 超时");
  });

  it("runDiagram：空描述不发；成功统计节点/边；guardrail 降级有标注；抛错报「出错」", async () => {
    const { result } = await mountCopilot();

    act(() => { result.current.setArchDesc("  "); });
    await act(async () => { await result.current.runDiagram(); });
    expect(generateDiagramMock).not.toHaveBeenCalled(); // 空描述守卫

    act(() => { result.current.setArchDesc("三层架构"); });
    generateDiagramMock.mockResolvedValueOnce(diagramOut());
    await act(async () => { await result.current.runDiagram(); });
    expect(generateDiagramMock).toHaveBeenCalledWith("三层架构");
    expect(result.current.dgNote).toBe("完成：3 节点 · 2 边");
    expect(result.current.dgGuardrail).toBeUndefined();

    generateDiagramMock.mockResolvedValueOnce(diagramOut("LLM 超时"));
    await act(async () => { await result.current.runDiagram(); });
    expect(result.current.dgNote).toBe("完成：3 节点 · 2 边（LLM 不可用，已规则降级：LLM 超时）");
    expect(result.current.dgGuardrail).toBe("LLM 超时");

    generateDiagramMock.mockRejectedValueOnce(new Error("后端 500"));
    await act(async () => { await result.current.runDiagram(); });
    expect(result.current.dgNote).toBe("出错：Error: 后端 500");
  });
});
