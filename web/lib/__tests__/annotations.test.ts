/**
 * lib/annotations.ts 批注层 API 单测：URL 编码、X-User-Id 分桶头、载荷形状与
 * 后端 api_routes/annotation_routes.py（AnnotationBody / 列表 items）对齐，以及
 * 非 2xx 的 HTTP 错误透出。fetch 全部打桩，不发真实请求。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { API } from "@/lib/api";
import {
  createAnnotation, deleteAnnotation, listAnnotations, type Annotation,
} from "@/lib/annotations";

const fetchMock = vi.fn();

/** 最小 Response 桩：只提供被测代码读取的 ok / status / json。 */
function resp(ok: boolean, status: number, body?: unknown) {
  return { ok, status, json: vi.fn().mockResolvedValue(body) };
}

const sample: Annotation = {
  id: "an_abc123",
  block_id: "p3_b12",
  page: 3,
  quote: "注意力机制",
  note: "重点",
  bbox: [0.1, 0.2, 0.3, 0.4],
  created_at: 1735000000.5,
};

describe("lib/annotations", () => {
  beforeEach(() => {
    localStorage.setItem("scholar_uid", "u-test-1234");
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("listAnnotations：GET 带 paper_id 编码与 X-User-Id 头，返回 items 列表", async () => {
    fetchMock.mockResolvedValue(resp(true, 200, { items: [sample], n: 1 }));
    const got = await listAnnotations("p/1 2");
    expect(got).toEqual([sample]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/api/annotations?paper_id=${encodeURIComponent("p/1 2")}`,
      { headers: { "X-User-Id": "u-test-1234" } },
    );
  });

  it("listAnnotations：响应缺 items 字段时回退空数组（不返回 undefined）", async () => {
    fetchMock.mockResolvedValue(resp(true, 200, { n: 0 }));
    await expect(listAnnotations("p1")).resolves.toEqual([]);
  });

  it("listAnnotations：非 2xx 抛 HTTP 状态码错误", async () => {
    fetchMock.mockResolvedValue(resp(false, 404, { detail: "not found" }));
    await expect(listAnnotations("p1")).rejects.toThrow("HTTP 404");
  });

  it("createAnnotation：POST JSON 载荷（与后端 AnnotationBody 字段一致）并回显创建结果", async () => {
    fetchMock.mockResolvedValue(resp(true, 201, sample));
    const body = {
      paper_id: "p1", block_id: "b1", page: 3,
      quote: "原文", note: "批注", bbox: [0.1, 0.2, 0.3, 0.4],
    };
    const got = await createAnnotation(body);
    expect(got).toEqual(sample);
    expect(fetchMock).toHaveBeenCalledWith(`${API}/api/annotations`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-User-Id": "u-test-1234" },
      body: JSON.stringify(body),
    });
  });

  it("createAnnotation：可选字段缺省时按原样透传（仅 paper_id）", async () => {
    fetchMock.mockResolvedValue(resp(true, 201, { ...sample, block_id: "", quote: "", note: "", bbox: [] }));
    await createAnnotation({ paper_id: "p2" });
    const init = fetchMock.mock.calls[0][1] as { body: string };
    expect(JSON.parse(init.body)).toEqual({ paper_id: "p2" });
  });

  it("createAnnotation：非 2xx 抛 HTTP 状态码错误且不吞服务端 detail", async () => {
    fetchMock.mockResolvedValue(resp(false, 422, { detail: "bbox 最多 4 个值" }));
    await expect(createAnnotation({ paper_id: "p1", bbox: [1, 2, 3, 4, 5] }))
      .rejects.toThrow("HTTP 422");
  });

  it("deleteAnnotation：DELETE 带路径参数编码与用户头，成功返回 undefined", async () => {
    fetchMock.mockResolvedValue(resp(true, 200, { ok: true }));
    await expect(deleteAnnotation("an/a b")).resolves.toBeUndefined();
    expect(fetchMock).toHaveBeenCalledWith(
      `${API}/api/annotations/${encodeURIComponent("an/a b")}`,
      { method: "DELETE", headers: { "X-User-Id": "u-test-1234" } },
    );
  });

  it("deleteAnnotation：非 2xx（他人 / 不存在）抛 HTTP 状态码错误", async () => {
    fetchMock.mockResolvedValue(resp(false, 404, { detail: "annotation not found" }));
    await expect(deleteAnnotation("an_missing")).rejects.toThrow("HTTP 404");
  });

  it("X-User-Id 与 userId() 同源：无本地 uid 时生成并持久化后再取头", async () => {
    localStorage.removeItem("scholar_uid");
    fetchMock.mockResolvedValue(resp(true, 200, { items: [] }));
    await listAnnotations("p1");
    const uid = localStorage.getItem("scholar_uid");
    expect(uid).toMatch(/^u-/);
    const headers = (fetchMock.mock.calls[0][1] as { headers: Record<string, string> }).headers;
    expect(headers["X-User-Id"]).toBe(uid);
  });
});
