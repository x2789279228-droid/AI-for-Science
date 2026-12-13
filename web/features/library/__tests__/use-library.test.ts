/**
 * useLibrary 单测（质量审计补测：文献库域此前无 hook 级测试）。
 * 钉住 R14 迁出契约（hook 头注释口径，断言行为而非实现）：
 * - 双模式列表：挂载按 (active, include_archived) 两次 listPapers，族视图仅专业模式拉取；
 *   列表失败显式置 listFailed（后端未起 ≠ 库为空），重试成功后清除。
 * - last_job 播种：仅未解析论文并入本地任务表并按 1s 轮询裸 fetch /api/jobs/{id}；
 *   终态（done/error）失效 api/papers 缓存并重拉列表、推进队列相位；
 *   查询连续失败 8 次止损标 error 并 island 报警；卸载停表。
 * - 上传队列：XHR 进度回调驱动 frac/「上传中 N%」；uploading→parsing（带 job_id）/
 *   reused（exact_file）/done（无 job_id）/error 相位逐文件独立；全部成功才报成功汇总。
 * - 族分组（L8）：≥2 成员成组，单成员族与散篇平铺。
 * - 写操作：去重三态决策、行内重命名（空标题不发请求）、重解析登记任务、删除/恢复后刷新。
 * 网络层全部 mock：@/lib/api 域函数打桩；job 轮询走裸 fetch，用 stubGlobal 拦截；
 * island 为 tsx 依赖（见 vitest.config 注释）按参考用例打桩；定时器统一 fake。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DedupAlert, FamilyGroup, Job, Paper, UploadResult } from "@/lib/api";

const listPapersMock = vi.fn();
const fetchFamiliesMock = vi.fn();
const uploadPaperMock = vi.fn();
const dedupDecisionMock = vi.fn();
const deletePaperMock = vi.fn();
const renamePaperMock = vi.fn();
const reparsePaperMock = vi.fn();
const restorePaperMock = vi.fn();
const invalidateApiCacheMock = vi.fn();
const islandEmitMock = vi.fn();
const fetchMock = vi.fn();

vi.mock("@/lib/api", () => ({
  API: "http://api.test",
  dedupDecision: (...a: unknown[]) => dedupDecisionMock(...a),
  deletePaper: (...a: unknown[]) => deletePaperMock(...a),
  fetchFamilies: (...a: unknown[]) => fetchFamiliesMock(...a),
  invalidateApiCache: (...a: unknown[]) => invalidateApiCacheMock(...a),
  listPapers: (...a: unknown[]) => listPapersMock(...a),
  renamePaper: (...a: unknown[]) => renamePaperMock(...a),
  reparsePaper: (...a: unknown[]) => reparsePaperMock(...a),
  restorePaper: (...a: unknown[]) => restorePaperMock(...a),
  uploadPaperWithProgress: (...a: unknown[]) => uploadPaperMock(...a),
}));
// island.tsx 是 tsx 依赖（见 vitest.config 注释）——hook 测试只关心状态机，打桩掉；
// emit 用稳定 spy 以便断言 island 事件（上传汇总/任务失联报警）
vi.mock("@/lib/island", () => ({
  useIsland: () => ({ event: null, emit: islandEmitMock, dismiss: vi.fn() }),
}));

import { useLibrary } from "../useLibrary";

const paper = (over: Partial<Paper> & { id: string }): Paper => ({
  title: `《${over.id}》`, arxiv_id: "", page_count: 1, supersedes: "",
  parsed: true, docir_path: "", created_at: 0, ...over,
});

const job = (id: string, status: Job["status"], over: Partial<Job> = {}): Job => ({
  id, status, progress: 0, message: "", ...over,
});

const fam = (familyId: string, versionIds: string[]): FamilyGroup => ({
  family_id: familyId,
  canonical_id: versionIds[versionIds.length - 1],
  canonical_title: "",
  canonical_version: "v2",
  pending_alerts: 0,
  versions: versionIds.map((id, i) => ({
    id, title: `《${id}》`, version: `v${i + 1}`, arxiv_id: "",
    status: "active", page_count: 1, pending_alerts: 0, created_at: 0,
  })),
});

const alert = (over: Partial<DedupAlert> = {}): DedupAlert => ({
  id: "al1", score: 0.9, breakdown: {}, reason: "标题近似",
  direction: "new", other_paper_id: "p_old", other_title: "旧标题",
  other_version: "v1", duplicate_of: "p_old", title: "《新标题》", ...over,
});

const file = (name: string) => new File(["%PDF-1.4"], name, { type: "application/pdf" });

/** 挂载并排空挂载 refresh 的微任务链（fake timers 下不用 waitFor，避免与其纠缠）。 */
async function mountLibrary(docType: "paper" | "general" = "paper", isGeneral = false) {
  const h = renderHook(() => useLibrary(docType, isGeneral));
  await act(async () => {});
  return h;
}

beforeEach(() => {
  vi.useFakeTimers();
  listPapersMock.mockReset();
  fetchFamiliesMock.mockReset();
  uploadPaperMock.mockReset();
  dedupDecisionMock.mockReset();
  deletePaperMock.mockReset();
  renamePaperMock.mockReset();
  reparsePaperMock.mockReset();
  restorePaperMock.mockReset();
  invalidateApiCacheMock.mockReset();
  islandEmitMock.mockReset();
  fetchMock.mockReset();
  listPapersMock.mockResolvedValue([]);
  fetchFamiliesMock.mockResolvedValue([]);
  vi.stubGlobal("fetch", fetchMock);   // job 轮询用裸 fetch，一并拦截
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("useLibrary 列表拉取与 job 轮询", () => {
  it("挂载即按双模式拉列表：listPapers 两次精确参数，族视图仅专业模式拉取，归档行归入 archived", async () => {
    listPapersMock.mockImplementation(async (includeArchived?: boolean) =>
      includeArchived
        ? [paper({ id: "p1" }), paper({ id: "p2", status: "archived" })]
        : [paper({ id: "p1" })]);
    fetchFamiliesMock.mockResolvedValue([fam("f1", ["p1"])]);

    const { result } = await mountLibrary("paper", false);
    expect(listPapersMock).toHaveBeenCalledTimes(2);
    expect(listPapersMock.mock.calls[0]).toEqual([false, "paper"]);
    expect(listPapersMock.mock.calls[1]).toEqual([true, "paper"]);
    expect(fetchFamiliesMock).toHaveBeenCalledTimes(1);
    expect(result.current.papers.map((p) => p.id)).toEqual(["p1"]);
    expect(result.current.archived.map((p) => p.id)).toEqual(["p2"]);
    expect(result.current.families).toHaveLength(1);
    expect(result.current.listFailed).toBe(false);

    // 普通模式：普通文档无版本族，不拉族视图，docType 参数照常透传
    fetchFamiliesMock.mockClear();
    renderHook(() => useLibrary("general", true));
    await act(async () => {});
    expect(fetchFamiliesMock).not.toHaveBeenCalled();
    expect(listPapersMock.mock.calls.at(-1)).toEqual([true, "general"]);
  });

  it("列表拉取失败置 listFailed（不冒充空态），重试成功后清除并重拉", async () => {
    listPapersMock.mockRejectedValue(new Error("HTTP 503"));
    const { result } = renderHook(() => useLibrary("paper", false));
    await act(async () => {});
    expect(result.current.listFailed).toBe(true);
    expect(result.current.papers).toEqual([]);

    listPapersMock.mockResolvedValue([paper({ id: "p1" })]);
    act(() => { result.current.retryList(); });
    await act(async () => {});
    expect(result.current.listFailed).toBe(false);
    expect(result.current.papers.map((p) => p.id)).toEqual(["p1"]);
    expect(listPapersMock).toHaveBeenCalledTimes(4);   // 失败 2 + 重试 2
  });

  it("未解析论文的 last_job 播种进任务表并按 1s 轮询；已解析论文不播种", async () => {
    listPapersMock.mockResolvedValue([
      paper({ id: "p1", parsed: false, last_job: job("j1", "running") }),
      paper({ id: "p2", parsed: true, last_job: job("j2", "done") }),
      paper({ id: "p3", parsed: false }),
    ]);
    fetchMock.mockResolvedValue({
      ok: true, status: 200,
      json: async () => job("j1", "running", { progress: 40, message: "解析中" }),
    });
    const { result } = await mountLibrary();
    expect(Object.keys(result.current.jobs)).toEqual(["j1"]);
    expect(result.current.paperJob).toEqual({ p1: "j1" });

    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("http://api.test/api/jobs/j1");
    expect(result.current.jobs.j1?.progress).toBe(40);   // 载荷并入本地任务表

    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(fetchMock).toHaveBeenCalledTimes(2);          // running 持续轮询
  });

  it("解析终态：done → 队列「解析完成」+ 失效列表缓存 + 重拉列表；error → 沿用后端 message；终态后停止轮询", async () => {
    uploadPaperMock.mockImplementationOnce(async () => ({ paper_id: "p1", job_id: "j1" }));
    uploadPaperMock.mockImplementationOnce(async () => ({ paper_id: "p2", job_id: "j2" }));
    fetchMock.mockImplementation(async (url: unknown) => ({
      ok: true, status: 200,
      json: async () => String(url).endsWith("/j1")
        ? job("j1", "done", { progress: 100, message: "解析完成" })
        : job("j2", "error", { message: "显存不足被杀" }),
    }));
    const { result } = await mountLibrary();
    await act(async () => { await result.current.upload([file("a.pdf"), file("b.pdf")]); });
    expect(listPapersMock).toHaveBeenCalledTimes(4);   // 挂载 2 + 上传完 refresh 2

    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(fetchMock).toHaveBeenCalledTimes(2);        // 两个 running 任务同一 tick 各查一次
    expect(result.current.queue[0]).toMatchObject({ jobId: "j1", phase: "done", message: "解析完成" });
    expect(result.current.queue[1]).toMatchObject({ jobId: "j2", phase: "error", message: "显存不足被杀" });
    expect(result.current.jobs.j1).toMatchObject({ status: "done" });
    expect(result.current.jobs.j2).toMatchObject({ status: "error" });
    expect(invalidateApiCacheMock).toHaveBeenCalledTimes(2);
    expect(invalidateApiCacheMock).toHaveBeenCalledWith("api/papers");
    expect(listPapersMock).toHaveBeenCalledTimes(8);   // 每个终态任务各触发一次 refresh（2 次 listPapers）

    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(fetchMock).toHaveBeenCalledTimes(2);        // 终态后不再轮询
  });

  it("任务查询连续失败 8 次：任务标记 error、island 报警并停止追踪", async () => {
    listPapersMock.mockResolvedValue([paper({ id: "p1", parsed: false, last_job: job("j1", "running") })]);
    fetchMock.mockResolvedValue({ ok: false, status: 404, json: async () => ({}) });
    const { result } = await mountLibrary();

    await act(async () => { await vi.advanceTimersByTimeAsync(8000); });
    expect(fetchMock).toHaveBeenCalledTimes(8);
    expect(result.current.jobs.j1).toMatchObject({ status: "error" });
    expect(result.current.jobs.j1?.message).toContain("HTTP 404");
    expect(islandEmitMock).toHaveBeenCalledWith(expect.objectContaining({
      key: "job", kind: "error", title: "解析任务失去响应",
    }));

    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(fetchMock).toHaveBeenCalledTimes(8);        // 止损：不再每秒空转
  });

  it("卸载后轮询停止：interval 已清，不再查询任务", async () => {
    listPapersMock.mockResolvedValue([paper({ id: "p1", parsed: false, last_job: job("j1", "queued") })]);
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => job("j1", "queued") });
    const { unmount } = await mountLibrary();
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("useLibrary 上传队列", () => {
  it("上传主路径：进度回调驱动 frac/「上传中 N%」，拿到 job_id 转 parsing 并登记任务，全成才报成功", async () => {
    let resolveUp!: (v: UploadResult) => void;
    uploadPaperMock.mockImplementation((_f: File, onProgress: (frac: number) => void) => {
      onProgress(0.25);
      onProgress(0.5);
      return new Promise<UploadResult>((r) => { resolveUp = r; });
    });
    const { result } = await mountLibrary();

    act(() => { void result.current.upload([file("a.pdf")]); });
    expect(result.current.queue).toHaveLength(1);
    expect(result.current.queue[0]).toMatchObject({
      name: "a.pdf", phase: "uploading", frac: 0.5, message: "上传中 50%",
    });
    expect(uploadPaperMock.mock.calls[0][2]).toBe("paper");   // docType 透传（归属当前模式）

    await act(async () => { resolveUp({ paper_id: "p1", job_id: "j1" }); await Promise.resolve(); });
    expect(result.current.queue[0]).toMatchObject({
      phase: "parsing", frac: 1, paperId: "p1", jobId: "j1", message: "排队解析…",
    });
    expect(result.current.jobs.j1).toMatchObject({ id: "j1", status: "queued", progress: 0 });
    expect(result.current.paperJob.p1).toBe("j1");
    const last = islandEmitMock.mock.calls.at(-1)?.[0] as { kind: string; title: string };
    expect(last).toMatchObject({ kind: "success", title: "上传完成(1 个文件)" });
  });

  it("exact_file 复用与无 job_id 直达完成按文件独立落位，且不建解析任务", async () => {
    uploadPaperMock.mockImplementationOnce(async () => ({ dedup: "exact_file", existing_title: "旧文" }));
    uploadPaperMock.mockImplementationOnce(async () => ({ paper_id: "p9" }));
    const { result } = await mountLibrary();

    await act(async () => { await result.current.upload([file("b.pdf"), file("c.pdf")]); });
    expect(result.current.queue).toHaveLength(2);
    expect(result.current.queue[0]).toMatchObject({
      name: "b.pdf", phase: "reused", message: "与《旧文》文件相同，已复用",
    });
    expect(result.current.queue[1]).toMatchObject({ name: "c.pdf", phase: "done", message: "完成" });
    expect(result.current.jobs).toEqual({});           // 两条路径都不进解析轮询
    expect(listPapersMock).toHaveBeenCalledTimes(4);   // 上传完统一 refresh 一次
  });

  it("单个文件上传失败不影响其余：失败件落 error，成功件照常 parsing，汇总按失败数报错", async () => {
    uploadPaperMock.mockImplementationOnce(async () => { throw new Error("配额已满"); });
    uploadPaperMock.mockImplementationOnce(async () => ({ paper_id: "p2", job_id: "j2" }));
    const { result } = await mountLibrary();

    await act(async () => { await result.current.upload([file("bad.pdf"), file("good.pdf")]); });
    expect(result.current.queue[0]).toMatchObject({ name: "bad.pdf", phase: "error", message: "配额已满" });
    expect(result.current.queue[1]).toMatchObject({ name: "good.pdf", phase: "parsing", jobId: "j2" });
    const last = islandEmitMock.mock.calls.at(-1)?.[0] as { kind: string; title: string };
    expect(last).toMatchObject({ kind: "error", title: "上传完成：1/2 个文件失败" });
  });

  it("onDrop：只收 .pdf（其余扩展名被过滤），清 dragging 后走同一条上传管线", async () => {
    uploadPaperMock.mockResolvedValue({ paper_id: "p1", job_id: "j1" });
    const { result } = await mountLibrary();
    const pdf = file("a.pdf");
    const txt = new File(["x"], "b.txt", { type: "text/plain" });

    act(() => { result.current.setDragging(true); });
    const evt = {
      preventDefault: vi.fn(),
      dataTransfer: { files: [txt, pdf] },
    } as unknown as Parameters<typeof result.current.onDrop>[0];
    act(() => { result.current.onDrop(evt); });
    await act(async () => {});   // upload 后续相位落定
    expect(evt.preventDefault).toHaveBeenCalled();
    expect(result.current.dragging).toBe(false);
    expect(uploadPaperMock).toHaveBeenCalledTimes(1);   // 仅剩 pdf
    expect(uploadPaperMock.mock.calls[0][0]).toBe(pdf);
    expect(result.current.queue.map((q) => q.name)).toEqual(["a.pdf"]);
    expect(result.current.queue[0]).toMatchObject({ phase: "parsing", jobId: "j1" });

    uploadPaperMock.mockClear();
    const allTxt = {
      preventDefault: vi.fn(),
      dataTransfer: { files: [txt] },
    } as unknown as Parameters<typeof result.current.onDrop>[0];
    act(() => { result.current.onDrop(allTxt); });
    await act(async () => {});
    expect(uploadPaperMock).not.toHaveBeenCalled();     // 全非 pdf → 不触发上传，队列不变
    expect(result.current.queue.map((q) => q.name)).toEqual(["a.pdf"]);
  });

  it("上传队列上限 12：超出部分不入队，但文件仍逐个照常上传", async () => {
    uploadPaperMock.mockResolvedValue({ paper_id: "p1", job_id: "j1" });
    const { result } = await mountLibrary();
    const files = Array.from({ length: 15 }, (_, i) => file(`f${i}.pdf`));

    await act(async () => { await result.current.upload(files); });
    expect(uploadPaperMock).toHaveBeenCalledTimes(15);     // 上传本身不截断
    expect(result.current.queue.map((q) => q.name)).toEqual(files.slice(0, 12).map((f) => f.name));
  });
});

describe("useLibrary 族分组与写操作", () => {
  it("族分组：≥2 成员的族成组渲染，单成员族与散篇保持平铺", async () => {
    listPapersMock.mockImplementation(async (includeArchived?: boolean) =>
      includeArchived ? [] : [
        paper({ id: "pv1" }), paper({ id: "pv2" }), paper({ id: "psolo" }), paper({ id: "pv3" }),
      ]);
    fetchFamiliesMock.mockResolvedValue([fam("f1", ["pv1", "pv2"]), fam("f2", ["pv3"])]);

    const { result } = await mountLibrary();
    expect(result.current.grouped.groups).toEqual([
      {
        group: expect.objectContaining({ family_id: "f1" }),
        rows: [expect.objectContaining({ id: "pv1" }), expect.objectContaining({ id: "pv2" })],
      },
    ]);
    expect(result.current.grouped.singles.map((p) => p.id)).toEqual(["psolo", "pv3"]);
  });

  it("去重决策：带目标 id 精确调用、写 notice 并刷新；失败落 notice 且复位 busy", async () => {
    const p = paper({ id: "p_new" });
    const al = alert();
    let release!: () => void;
    dedupDecisionMock.mockImplementation(() => new Promise<void>((r) => { release = r; }));
    const { result } = await mountLibrary();
    expect(listPapersMock).toHaveBeenCalledTimes(2);

    act(() => { void result.current.decide(p, al, "cover"); });
    expect(result.current.busyId).toBe("p_new");       // 行级 busy 防重复提交
    act(() => { release(); });
    await act(async () => {});
    expect(result.current.busyId).toBe("");
    expect(dedupDecisionMock).toHaveBeenCalledWith("p_new", "cover", "p_old");
    expect(result.current.notice).toBe("已覆盖（旧版已归档）：《旧标题》");
    expect(listPapersMock).toHaveBeenCalledTimes(4);   // 成功决策触发列表刷新

    dedupDecisionMock.mockRejectedValueOnce(new Error("目标已删除"));
    await act(async () => { await result.current.decide(p, al, "coexist"); });
    expect(result.current.notice).toBe("目标已删除");
    expect(result.current.busyId).toBe("");
    expect(listPapersMock).toHaveBeenCalledTimes(4);   // 失败不刷新
  });

  it("行内重命名：空白标题不发请求；成功带 trim 后标题并刷新；失败落 notice", async () => {
    const p = paper({ id: "p1", title: "旧标题" });
    const { result } = await mountLibrary();

    act(() => { result.current.startRename(p); });
    expect(result.current.renameId).toBe("p1");
    expect(result.current.renameText).toBe("旧标题");

    act(() => { result.current.setRenameText("   "); });
    await act(async () => { await result.current.confirmRename(p); });
    expect(renamePaperMock).not.toHaveBeenCalled();
    expect(result.current.renameId).toBe("");          // 空白标题也退出编辑态

    act(() => { result.current.startRename(p); result.current.setRenameText("  新标题  "); });
    await act(async () => { await result.current.confirmRename(p); });
    expect(renamePaperMock).toHaveBeenCalledTimes(1);
    expect(renamePaperMock).toHaveBeenCalledWith("p1", "新标题");
    expect(result.current.renameId).toBe("");
    expect(listPapersMock).toHaveBeenCalledTimes(4);

    renamePaperMock.mockRejectedValueOnce(new Error("HTTP 400：标题过长"));
    act(() => { result.current.startRename(p); result.current.setRenameText("另一个标题"); });
    await act(async () => { await result.current.confirmRename(p); });
    expect(result.current.notice).toBe("HTTP 400：标题过长");
    expect(result.current.busyId).toBe("");
  });

  it("行操作：重解析登记 queued 任务并映射 paperJob；删除与恢复各调对应 API 并刷新", async () => {
    const p = paper({ id: "p1" });
    reparsePaperMock.mockResolvedValue({ paper_id: "p1", job_id: "rj1" });
    deletePaperMock.mockResolvedValue({ deleted: "p1", title: "x" });
    restorePaperMock.mockResolvedValue({ id: "p1", status: "active" });
    const { result } = await mountLibrary();
    expect(listPapersMock).toHaveBeenCalledTimes(2);

    await act(async () => { await result.current.rowActions(p, "reparse"); });
    expect(reparsePaperMock).toHaveBeenCalledWith("p1");
    expect(result.current.jobs.rj1).toMatchObject({ id: "rj1", status: "queued", message: "重新排队解析" });
    expect(result.current.paperJob.p1).toBe("rj1");
    expect(result.current.busyId).toBe("");

    await act(async () => { await result.current.rowActions(p, "delete"); });
    expect(deletePaperMock).toHaveBeenCalledWith("p1");
    expect(listPapersMock).toHaveBeenCalledTimes(4);

    await act(async () => { await result.current.restore(p); });
    expect(restorePaperMock).toHaveBeenCalledWith("p1");
    expect(listPapersMock).toHaveBeenCalledTimes(6);
  });
});
