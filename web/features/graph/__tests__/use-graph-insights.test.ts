/**
 * useGraphInsights 图谱洞察域单测：钉住四组 SSE 动作的状态机契约（hook 头注释：
 * 模块五 P0-2/P0-3 + 社区综述 + 研究缝隙）——
 * 1) runSurvey：status 进度 → delta 按节累积 → final 以后端整稿定稿并落 cached/统计注；
 *    守卫：不足 2 篇不发请求（hasGraph 守卫属 runSummary/runIdeas）、在途不重入、
 *    latest-ref 取当前渲染闭包的 activeIds；
 * 2) 各流终态兜底：EOF 无终帧（terminal 标志）→ busy 复位 + 连接中断提示；
 *    error 帧 → 出错提示；请求异常 → 请求失败提示，busy 均复位；
 * 3) runSummary：delta 累积被 final 后端整文覆盖（claims/anchors/guardrails 落地）；
 * 4) runIdeas：status 更新进度、final 分 solved/open 并报总数；ideasBusy 在途置位、
 *    结束复位（.finally 兜底）、在途不重入；
 * 5) runChecks：final 落清单；已有结果时再点只清空不重发（toggle），第三次重新请求；
 * 6) exportSurveyMd：按 # 标题 + ## 各节拼 MD，经 Blob 触发 survey.md 下载。
 * SSE 层全部 mock（@/lib/api 四个 stream 函数 + island tsx 依赖），不发真实请求。
 */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { FutureCheckItem, IdeaItem, SurveyOut } from "@/lib/api";

const streamSurveyMock = vi.fn();
const streamFutureChecksMock = vi.fn();
const streamCommunitySummaryMock = vi.fn();
const streamIdeasMock = vi.fn();

vi.mock("@/lib/api", () => ({
  streamSurvey: (...a: unknown[]) => streamSurveyMock(...a),
  streamFutureChecks: (...a: unknown[]) => streamFutureChecksMock(...a),
  streamCommunitySummary: (...a: unknown[]) => streamCommunitySummaryMock(...a),
  streamIdeas: (...a: unknown[]) => streamIdeasMock(...a),
}));
vi.mock("@/lib/island", () => ({
  useIsland: () => ({ event: null, emit: vi.fn(), dismiss: vi.fn() }),
}));

import { useGraphInsights, type GraphInsightsOpts } from "../useGraphInsights";

type SurveyHandlersT = {
  status?: (d: { stage: string; note: string }) => void;
  delta?: (d: { section: string; text: string }) => void;
  final?: (d: SurveyOut) => void;
  error?: (d: { message: string }) => void;
};
type SummaryHandlersT = {
  status?: (d: { stage: string; note: string }) => void;
  delta?: (d: { text: string }) => void;
  final?: (d: { summary: string; claims: Record<string, unknown>[]; anchors: Record<string, unknown>; guardrails: string[] }) => void;
  error?: (d: { message: string }) => void;
  done?: () => void;
};
type IdeasHandlersT = {
  status?: (d: { stage: string; note: string }) => void;
  final?: (d: { solved: IdeaItem[]; open: IdeaItem[]; total: number }) => void;
  error?: (d: { message: string }) => void;
  done?: () => void;
};
type ChecksHandlersT = {
  status?: (d: { stage: string; note: string }) => void;
  final?: (d: { items: FutureCheckItem[]; total: number }) => void;
  error?: (d: { message: string }) => void;
};

const opts = (over: Partial<GraphInsightsOpts> = {}): GraphInsightsOpts => ({
  hasGraph: true,
  graphNodes: ["g1", "g2"],
  activeIds: ["p1", "p2"],
  commId: 3,
  ...over,
});

function deferred(): { promise: Promise<void>; resolve: () => void; reject: (e: unknown) => void } {
  let resolve!: () => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<void>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

/** 泄干微任务队列：resolve 后让 hook 的 .then/.catch/.finally 链在 act 内落地。 */
async function drain(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 10; i++) await Promise.resolve();
  });
}

const idea = (id: number, text: string): IdeaItem => ({
  id, idea_text: text, source_paper: "g1",
  anchor: { page: 1, bbox: [0, 0, 1, 1], section_path: "Conclusion" },
  successors: [], cited_count: 0, status: "open", reason: "", evidence: [],
});

const check = (text: string): FutureCheckItem => ({
  idea_text: text, source_paper: "g1", verdict: "open_unverified", confidence: 0.5,
  reason: "无外部证据", external: [],
});

describe("useGraphInsights 图谱洞察域", () => {
  beforeEach(() => {
    streamSurveyMock.mockReset();
    streamFutureChecksMock.mockReset();
    streamCommunitySummaryMock.mockReset();
    streamIdeasMock.mockReset();
  });

  it("runSurvey 全程：status 进度、delta 按节累积、final 以后端整稿定稿并落 cached/统计注", async () => {
    let on: SurveyHandlersT | null = null;
    const d = deferred();
    streamSurveyMock.mockImplementation((_ids: unknown, h: SurveyHandlersT) => { on = h; return d.promise; });
    const { result } = renderHook(() => useGraphInsights(opts()));
    act(() => { result.current.runSurvey(); });
    expect(result.current.surveying).toBe(true);
    expect(result.current.surveyNote).toBe("收集证据…");
    expect(streamSurveyMock).toHaveBeenCalledTimes(1);
    expect(streamSurveyMock.mock.calls[0][0]).toEqual(["p1", "p2"]);

    act(() => { on!.status?.({ stage: "retrieval", note: "检索证据中" }); });
    expect(result.current.surveyNote).toBe("检索证据中");
    act(() => { on!.delta?.({ section: "背景", text: "甲" }); });
    act(() => { on!.delta?.({ section: "背景", text: "乙" }); });
    act(() => { on!.delta?.({ section: "方法", text: "丙" }); });
    expect(result.current.surveySections).toEqual([
      { title: "背景", content: "甲乙", claims: [], anchors: {} },
      { title: "方法", content: "丙", claims: [], anchors: {} },
    ]);

    await act(async () => {
      on!.final?.({ sections: [{ title: "总结", content: "后端定稿", claims: [], anchors: {} }],
        stats: { years: [2019, 2024] }, cached: true });
      d.resolve();
      for (let i = 0; i < 6; i++) await Promise.resolve();
    });
    expect(result.current.surveySections.map((s) => s.content)).toEqual(["后端定稿"]);   // 整稿覆盖流式拼接
    expect(result.current.surveyCached).toBe(true);
    expect(result.current.surveying).toBe(false);
    expect(result.current.surveyNote).toBe("完成：1 节 · 2019–2024");
  });

  it("runSurvey 守卫：不足 2 篇不发请求；在途不重入；latest-ref 取最新 activeIds", async () => {
    // 注：runSurvey 守卫只有 surveying || activeIds.length < 2（hasGraph 是 runSummary/runIdeas 的守卫）
    const { result, rerender } = renderHook(
      ({ o }: { o: GraphInsightsOpts }) => useGraphInsights(o),
      { initialProps: { o: opts({ activeIds: ["p1"] }) } },
    );
    act(() => { result.current.runSurvey(); });
    expect(streamSurveyMock).not.toHaveBeenCalled();

    const d = deferred();
    streamSurveyMock.mockImplementation((_ids: unknown, _h: SurveyHandlersT) => d.promise);
    rerender({ o: opts({ activeIds: ["p1", "p2"] }) });
    act(() => { result.current.runSurvey(); });
    expect(result.current.surveying).toBe(true);
    expect(streamSurveyMock).toHaveBeenCalledTimes(1);
    expect(streamSurveyMock.mock.calls[0][0]).toEqual(["p1", "p2"]);   // latest-ref 读当前渲染闭包
    act(() => { result.current.runSurvey(); });                        // 在途重入被拦
    expect(streamSurveyMock).toHaveBeenCalledTimes(1);
    await act(async () => { d.resolve(); for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(result.current.surveying).toBe(false);
  });

  it("runSurvey 终态兜底：EOF 无终帧 → 连接中断注；error 帧 → 出错注（EOF 兜底不得覆盖）；请求异常 → 请求失败注；busy 均复位", async () => {
    let on: SurveyHandlersT | null = null;
    const d1 = deferred();
    streamSurveyMock.mockImplementation((_ids: unknown, h: SurveyHandlersT) => { on = h; return d1.promise; });
    const { result } = renderHook(() => useGraphInsights(opts()));
    act(() => { result.current.runSurvey(); });
    await act(async () => { d1.resolve(); for (let i = 0; i < 6; i++) await Promise.resolve(); });   // EOF 无终帧
    expect(result.current.surveying).toBe(false);
    expect(result.current.surveyNote).toBe("出错：连接中断，综述流未返回终态");

    const d2 = deferred();
    streamSurveyMock.mockImplementation((_ids: unknown, h: SurveyHandlersT) => { on = h; return d2.promise; });
    act(() => { result.current.runSurvey(); });
    act(() => { on!.error?.({ message: "后端挤爆" }); });
    expect(result.current.surveyNote).toBe("出错：后端挤爆");
    expect(result.current.surveying).toBe(false);
    await act(async () => { d2.resolve(); for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(result.current.surveyNote).toBe("出错：后端挤爆");   // terminal 已置位：EOF 兜底不覆盖 error 帧

    streamSurveyMock.mockRejectedValueOnce(new Error("网络炸了"));
    act(() => { result.current.runSurvey(); });
    await drain();
    expect(result.current.surveying).toBe(false);
    expect(result.current.surveyNote).toBe("请求失败：Error: 网络炸了");
  });

  it("runSummary：delta 累积被 final 后端整文覆盖，claims/anchors/guardrails 落地；hasGraph=false 不发请求；在途不重入", async () => {
    const { result, rerender } = renderHook(
      ({ o }: { o: GraphInsightsOpts }) => useGraphInsights(o),
      { initialProps: { o: opts({ hasGraph: false }) } },
    );
    act(() => { result.current.runSummary(); });
    expect(streamCommunitySummaryMock).not.toHaveBeenCalled();

    let on: SummaryHandlersT | null = null;
    const d = deferred();
    streamCommunitySummaryMock.mockImplementation((_ids: unknown, _cid: unknown, h: SummaryHandlersT) => { on = h; return d.promise; });
    rerender({ o: opts() });
    act(() => { result.current.runSummary(); });
    expect(result.current.summarizing).toBe(true);
    expect(streamCommunitySummaryMock).toHaveBeenCalledTimes(1);
    expect(streamCommunitySummaryMock.mock.calls[0][0]).toEqual(["g1", "g2"]);   // graphNodes
    expect(streamCommunitySummaryMock.mock.calls[0][1]).toBe(3);                 // commId
    act(() => { result.current.runSummary(); });                                 // 在途不重入
    expect(streamCommunitySummaryMock).toHaveBeenCalledTimes(1);

    act(() => { on!.delta?.({ text: "第一句。" }); });
    act(() => { on!.delta?.({ text: "第二句。[E1]" }); });
    expect(result.current.summary).toBe("第一句。第二句。[E1]");
    await act(async () => {
      on!.final?.({ summary: "校验后整文", claims: [{ t: 1 }], anchors: { E1: {} }, guardrails: ["x"] });
      d.resolve();
      for (let i = 0; i < 6; i++) await Promise.resolve();
    });
    expect(result.current.summary).toBe("校验后整文");
    expect(result.current.claims).toEqual([{ t: 1 }]);
    expect(result.current.anchors).toEqual({ E1: {} });
    expect(result.current.guardrails).toEqual(["x"]);
    expect(result.current.summarizing).toBe(false);
  });

  it("runSummary EOF 无终帧：busy 复位并给出连接中断注", async () => {
    const d = deferred();
    streamCommunitySummaryMock.mockImplementation(() => d.promise);
    const { result } = renderHook(() => useGraphInsights(opts()));
    act(() => { result.current.runSummary(); });
    expect(result.current.summarizing).toBe(true);
    await act(async () => { d.resolve(); for (let i = 0; i < 6; i++) await Promise.resolve(); });
    expect(result.current.summarizing).toBe(false);
    expect(result.current.summary).toBe("（连接中断：综述流未返回终态）");
  });

  it("runIdeas：status 更新进度、final 分 solved/open 并报总数；在途不重入、结束 busy 复位", async () => {
    let on: IdeasHandlersT | null = null;
    const d = deferred();
    streamIdeasMock.mockImplementation((_ids: unknown, h: IdeasHandlersT) => { on = h; return d.promise; });
    const { result } = renderHook(() => useGraphInsights(opts()));
    act(() => { result.current.runIdeas(); });
    expect(result.current.ideasBusy).toBe(true);
    expect(result.current.ideasMsg).toBe("扫描 Conclusion/Limitation…");
    expect(streamIdeasMock).toHaveBeenCalledTimes(1);
    expect(streamIdeasMock.mock.calls[0][0]).toEqual(["g1", "g2"]);
    act(() => { result.current.runIdeas(); });   // 在途不重入
    expect(streamIdeasMock).toHaveBeenCalledTimes(1);
    act(() => { on!.status?.({ stage: "dedup", note: "去重中" }); });
    expect(result.current.ideasMsg).toBe("去重中");

    await act(async () => {
      on!.final?.({ solved: [idea(1, "已解决")], open: [idea(2, "开放甲"), idea(3, "开放乙")], total: 3 });
      d.resolve();
      for (let i = 0; i < 8; i++) await Promise.resolve();   // .finally 里 busy 复位也要落地
    });
    expect(result.current.ideas).toEqual({ solved: [idea(1, "已解决")], open: [idea(2, "开放甲"), idea(3, "开放乙")] });
    expect(result.current.ideasMsg).toBe("共 3 条想法");
    expect(result.current.ideasBusy).toBe(false);
  });

  it("runIdeas EOF 无终帧：busy 复位并提示连接中断，ideas 保持 null", async () => {
    const d = deferred();
    streamIdeasMock.mockImplementation(() => d.promise);
    const { result } = renderHook(() => useGraphInsights(opts()));
    act(() => { result.current.runIdeas(); });
    await act(async () => { d.resolve(); for (let i = 0; i < 8; i++) await Promise.resolve(); });
    expect(result.current.ideasBusy).toBe(false);
    expect(result.current.ideas).toBeNull();
    expect(result.current.ideasMsg).toBe("出错：连接中断，分析流未返回终态");
  });

  it("runChecks：final 落清单；已有结果时再点只清空不重发（toggle）；第三次重新请求并可走 error 帧", async () => {
    let on: ChecksHandlersT | null = null;
    const d = deferred();
    streamFutureChecksMock.mockImplementation((_ids: unknown, h: ChecksHandlersT) => { on = h; return d.promise; });
    const { result } = renderHook(() => useGraphInsights(opts()));
    act(() => { result.current.runChecks(); });
    expect(result.current.checkMsg).toBe("抽取并去重 Future Work…");
    expect(streamFutureChecksMock).toHaveBeenCalledTimes(1);
    expect(streamFutureChecksMock.mock.calls[0][0]).toEqual(["p1", "p2"]);
    act(() => { on!.status?.({ stage: "s2", note: "查外部证据" }); });
    expect(result.current.checkMsg).toBe("查外部证据");
    await act(async () => {
      on!.final?.({ items: [check("想法一")], total: 1 });
      d.resolve();
      for (let i = 0; i < 6; i++) await Promise.resolve();
    });
    expect(result.current.checks).toEqual([check("想法一")]);
    expect(result.current.checkMsg).toBe("共 1 条（外部证据：S2）");

    act(() => { result.current.runChecks(); });   // toggle：清空结果，不重发请求
    expect(result.current.checks).toBeNull();
    expect(result.current.checkMsg).toBe("");
    expect(streamFutureChecksMock).toHaveBeenCalledTimes(1);

    act(() => { result.current.runChecks(); });   // 第三次：重新请求
    expect(streamFutureChecksMock).toHaveBeenCalledTimes(2);
    act(() => { on!.error?.({ message: "外部源超时" }); });
    expect(result.current.checkMsg).toBe("出错：外部源超时");
  });

  it("exportSurveyMd：按 # 标题 + ## 各节拼 MD，经 Blob 触发 survey.md 下载", async () => {
    const { result } = renderHook(() => useGraphInsights(opts()));
    act(() => {
      result.current.setSurveySections([
        { title: "背景", content: "内容甲", claims: [], anchors: {} },
        { title: "方法", content: "内容乙", claims: [], anchors: {} },
      ]);
    });
    const created: Blob[] = [];
    const createObjectURLMock = vi.fn((b: Blob) => { created.push(b); return "blob:survey"; });
    const revokeObjectURLMock = vi.fn();
    const U = URL as unknown as Record<string, unknown>;
    const prevCreate = U.createObjectURL;
    const prevRevoke = U.revokeObjectURL;
    U.createObjectURL = createObjectURLMock;
    U.revokeObjectURL = revokeObjectURLMock;
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => { /* 不真导航 */ });
    try {
      result.current.exportSurveyMd();
      expect(createObjectURLMock).toHaveBeenCalledTimes(1);
      expect(await created[0].text()).toBe(
        "# 领域综述（自动生成 · 机器草稿）\n\n## 背景\n\n内容甲\n\n## 方法\n\n内容乙",
      );
      const a = clickSpy.mock.instances[0] as HTMLAnchorElement;
      expect(a.download).toBe("survey.md");
      expect(a.href).toBe("blob:survey");
    } finally {
      clickSpy.mockRestore();
      if (prevCreate === undefined) delete U.createObjectURL; else U.createObjectURL = prevCreate;
      if (prevRevoke === undefined) delete U.revokeObjectURL; else U.revokeObjectURL = prevRevoke;
    }
  });
});
