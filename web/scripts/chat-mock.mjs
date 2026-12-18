/**
 * 富回答 mock（SSE 帧），供交付截图脚本复用（v5 起；v4-shots.mjs 内联了一份同款）。
 * 协议见 lib/api.ts：meta → memory_brief → plan → tool_call/result → evidence → verifier →
 * trace → reasoning_delta → retrieval → delta → final → done。
 * 只拦 POST /api/chat，其余请求放行；不触达后端、不产生会话数据。
 */
const P = "p1";
const LABEL = "Vaswani et al., 2017";
const anchor = (page, section_path, chunk_id) =>
  ({ page, section_path, paper_id: P, paper_label: LABEL, bbox: [], chunk_id, block_ids: [] });
const anchors = { E1: anchor(3, "3.2", "c1"), E2: anchor(5, "4.1", "c2"), E3: anchor(8, "6.1", "c3") };
const hits = [
  { chunk_id: "c1", paper_id: P, page: 3, section_path: "3.2", score: 0.82, rerank: 0.91, kind: "detail",
    text: "Multi-head attention allows the model to jointly attend to information from different representation subspaces at different positions." },
  { chunk_id: "c2", paper_id: P, page: 5, section_path: "4.1", score: 0.78, rerank: 0.88, kind: "detail",
    text: "Self-attention connects all positions with a constant number of operations, shortening the maximum path length." },
  { chunk_id: "c3", paper_id: P, page: 8, section_path: "6.1", score: 0.71, rerank: 0.84, kind: "table",
    text: "Table 2: variations on base/big models; BLEU on WMT14 EN-DE." },
];
const answer = [
  "## 核心结论",
  "",
  "多头自注意力在多数任务上稳定优于卷积基线 [E1]，优势主要来自**全局感受野**与**更短的路径长度** [E2]。",
  "",
  "### 关键机制",
  "",
  "1. 缩放点积注意力：$\\mathrm{Attention}(Q,K,V)=\\mathrm{softmax}\\!\\left(\\dfrac{QK^{\\top}}{\\sqrt{d_k}}\\right)V$",
  "2. 多头并行：把 Q/K/V 投影到 $h$ 个子空间，再拼接输出",
  "3. 位置编码：正弦/余弦编码注入序列顺序信息",
  "",
  "> 原文指出：模型不依赖循环与卷积，仅靠注意力即可建模全局依赖 [E1]。",
  "",
  "```python",
  "def attention(q, k, v, mask=None):",
  "    scores = q @ k.transpose(-2, -1) / math.sqrt(q.size(-1))",
  "    if mask is not None:",
  "        scores = scores.masked_fill(mask == 0, -1e9)",
  "    return torch.softmax(scores, dim=-1) @ v",
  "```",
  "",
  "| 模型 | 参数量 | BLEU（WMT14 EN-DE） |",
  "| --- | --- | --- |",
  "| Transformer (base) | 65M | 27.3 |",
  "| Transformer (big) | 213M | 28.4 |",
  "| ConvS2S | 216M | 25.2 |",
  "",
  "实验数据见第 6.1 节 [E3]。",
].join("\n");
const thinking = [
  "先拆解问题：要对比注意力机制与卷积基线的三个维度——感受野、路径长度、并行度。",
  "检索面 1：缩放点积注意力的定义（3.2 节）；检索面 2：与卷积的结构对比（4.1 节）；检索面 3：实验数据（6.1 节）。",
  "已命中 3 块高相关证据，rerank 均 > 0.8；其中 6.1 节的 BLEU 数值需要核对是否为原文数字。",
  "证据充分，开始组织回答。",
].join("");
const frame = (event, data) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const chunks = (s, n) => { const size = Math.ceil(s.length / n); return Array.from({ length: n }, (_, i) => s.slice(i * size, (i + 1) * size)); };

export const FRAMES = [
  frame("meta", { thread_id: "t-shot", conversation_id: "c-shot" }),
  frame("memory_brief", { empty: true }),
  frame("plan", { round: 1, mode: "generative", steps: [
    { step_id: "s1-1", title: "注意力机制定义", aspect: "method", paper_id: P, query: "scaled dot-product attention" },
    { step_id: "s1-2", title: "与卷积的结构对比", aspect: "comparison", paper_id: P, query: "attention versus convolution path length" },
    { step_id: "s1-3", title: "实验数据", aspect: "result", paper_id: P, query: "BLEU WMT14 results table" },
  ] }),
  frame("tool_call", { step_id: "s1-1", tool: "hybrid_retrieve", agent: "reader", args: { query: "scaled dot-product attention", top_k: 8 } }),
  frame("tool_result", { step_id: "s1-1", tool: "hybrid_retrieve", agent: "reader", ok: true,
    summary: "BM25 5 + dense 5 → RRF 融合，rerank 保留 3 块", refs: ["c1", "c2", "c3"], elapsed_ms: 412 }),
  frame("evidence", { channels: ["bm25", "dense"], bm25_count: 5, dense_count: 5, hits }),
  frame("verifier", { verdict: "pass", missing: [], evidence_count: 3, action: "respond" }),
  frame("trace", { node: "retrieve", title: "混合检索", summary: "BM25 + dense → RRF → rerank，3 块", payload: {} }),
  frame("trace", { node: "verify", title: "证据核验", summary: "3/3 块通过 L2 引文子串校验", payload: {} }),
  ...chunks(thinking, 6).map((t) => frame("reasoning_delta", { text: t })),
  frame("retrieval", { channels: ["bm25", "dense"], hits }),
  ...chunks(answer, 5).map((text) => frame("delta", { text })),
  frame("final", {
    answer, agent: "reader", mode: "generative", guardrails: [], anchors,
    thread_id: "t-shot", conversation_id: "c-shot", elapsed: 6.8,
    claims: [
      { text: "多头自注意力在多数任务上优于卷积基线", status: "supported",
        support: [{ eid: "E1", page: 3, section_path: "3.2", chunk_id: "c1", quote: "jointly attend to information from different representation subspaces" }],
        quote_status: "verified", quote_coverage: 0.92 },
      { text: "全局感受野与更短路径长度是主要优势来源", status: "supported",
        support: [{ eid: "E2", page: 5, section_path: "4.1", chunk_id: "c2", quote: "shortening the maximum path length" }],
        quote_status: "verified", quote_coverage: 0.88 },
      { text: "WMT14 上 BLEU 相对卷积基线提升约 3.2", status: "needs_check",
        support: [{ eid: "E3", page: 8, section_path: "6.1", chunk_id: "c3", quote: "Table 2: variations on base/big models" }],
        quote_status: "unverified", unverified_numbers: ["3.2"] },
    ],
  }),
  frame("done", {}),
].join("");

/** 与 e2e routeChatPost 同款：仅拦 POST /api/chat，其余放行。 */
export async function chatMock(route) {
  const req = route.request();
  if (req.method() !== "POST" || new URL(req.url()).pathname.replace(/\/+$/, "") !== "/api/chat") {
    return route.fallback();
  }
  await route.fulfill({ status: 200,
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" },
    body: FRAMES });
}
