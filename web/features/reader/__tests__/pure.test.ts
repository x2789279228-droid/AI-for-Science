/**
 * features/reader 纯函数模块单元测试（R12：阅读器逻辑层首次落测）。
 *
 * 运行：cd web && pnpm test:unit
 * 钉住口径：阅读顺序三级还原（demo/recorded/simulated 的重排与标注）、
 * 分组引用索引（[13,14] 逐号）、中英对照导出拼装（md/html、未译块仅原文）。
 */
import assert from "node:assert/strict";
import { test } from "vitest";

import { computeOrderOffMode, computeDisplayBlocks } from "@/features/reader/order-restore";
import { buildGlobalRefsIndex, buildRefsIndex } from "@/features/reader/refs-index";
import { buildBilingualDoc, downloadName, pairLabelOf } from "@/features/reader/export-doc";
import type { Block } from "@/features/reader/docir-types";

const blk = (id: string, x: number, text = id): Block =>
  ({ id, type: "paragraph", text, page: 0, bbox: [x, 0, 0.5, 0.1], section_path: "1" });

test("computeOrderOffMode：on→null；off 时 demo 命中本页 → recorded 有置换 → 否则 simulated", () => {
  const demo = { page: 3, x0_order: [1, 2] };
  const orders = { "4": [0, 1] };   // 键=0 基页码 → 人读第 5 页
  assert.equal(computeOrderOffMode(true, true, demo, orders, 3), null);
  assert.equal(computeOrderOffMode(false, false, demo, orders, 3), null, "非展示视图不还原");
  assert.equal(computeOrderOffMode(false, true, demo, orders, 3), "demo");
  assert.equal(computeOrderOffMode(false, true, demo, orders, 4), "simulated",
    "demo 仅命中本页；orders 键 0 基（page-1=3 无记录）→ simulated");
  assert.equal(computeOrderOffMode(false, true, demo, orders, 5), "recorded",
    "page-1=4 命中 orders['4']");
  assert.equal(computeOrderOffMode(false, true, undefined, undefined, 1), "simulated");
});

test("computeDisplayBlocks：recorded 按置换还原并标注 rawIdx；simulated 按 x0 升序", () => {
  const bs = [blk("a", 0.1), blk("b", 0.6), blk("c", 0.3)];
  // 置换语义：perm[k]=原始序第 k 块在重排后数组中的索引 → 展示序 = perm 逐项回原块
  const recorded = computeDisplayBlocks(bs, "recorded", undefined, { "0": [1, 2, 0] }, 1);
  assert.deepEqual(recorded.map((b) => b.id), ["b", "c", "a"],
    "perm=[1,2,0] → 依次取 bs[1],bs[2],bs[0]");
  assert.equal(recorded[0].orderMode, "recorded");
  assert.equal(recorded[0].rawIdx, 0);
  // 越界/非整数置换项被过滤
  const filtered = computeDisplayBlocks(bs, "recorded", undefined, { "0": [0, 9, -1] }, 1);
  assert.equal(filtered.length, 1);
  // simulated：x0 升序
  const sim = computeDisplayBlocks(bs, "simulated", undefined, undefined, 1);
  assert.deepEqual(sim.map((b) => b.id), ["a", "c", "b"]);
  assert.equal(sim[1].orderMode, "simulated");
  // 无模式 → 原数组
  assert.equal(computeDisplayBlocks(bs, null, undefined, undefined, 1), bs);
});

test("buildRefsIndex/buildGlobalRefsIndex：分组引用逐号映射，跨块去重", () => {
  const blocks = [
    { id: "b1", page: 0, text: "见 [1] 与 [13, 14]；再引 [1]。" },
    { id: "b2", page: 2, text: "复引 [14]。" },
  ];
  const idx = buildRefsIndex(blocks as Block[]);
  assert.deepEqual(idx.get(1), ["b1"]);
  assert.deepEqual(idx.get(13), ["b1"]);
  assert.deepEqual(idx.get(14), ["b1", "b2"], "两块都引 → 计数 2");
  assert.equal(idx.has(15), false);
  const g = buildGlobalRefsIndex(blocks);
  assert.deepEqual(g.get(14), { bid: "b1", page: 0 }, "全局索引只记首个引用块");
  assert.deepEqual(g.get(1), { bid: "b1", page: 0 });
  assert.equal(buildGlobalRefsIndex(undefined).size, 0);
});

test("buildBilingualDoc：md 附对照引用行 + html 转义；未译块仅原文", () => {
  const blocks: Block[] = [
    { id: "h", type: "heading", text: " intro", page: 0, bbox: [], section_path: "" },
    { id: "f", type: "formula", text: "E", latex: "E=mc^2", page: 0, bbox: [], section_path: "" },
    { id: "p", type: "paragraph", text: "A & B", page: 0, bbox: [], section_path: "" },
  ];
  const trans = { p: { text: "甲<乙", format_ok: true } };
  const md = buildBilingualDoc("md", { title: "T", blocks, tables: [], trans, transLang: "zh", stamp: "S" });
  assert.ok(md.content.startsWith("# T"));
  assert.ok(md.content.includes("##  intro"));
  assert.ok(md.content.includes("$$E=mc^2$$"));
  assert.ok(md.content.includes("A & B"));
  assert.ok(md.content.includes("> 甲<乙"), "已译块附对照行");
  assert.equal(md.mime, "text/markdown;charset=utf-8");
  assert.equal(md.ext, "zh-en.md");

  const html = buildBilingualDoc("html", { title: "T", blocks, tables: [], trans, transLang: "en", stamp: "S" });
  assert.ok(html.content.includes("<h2> intro</h2>"));
  assert.ok(html.content.includes("$$E=mc^2$$"));
  assert.ok(html.content.includes("A &amp; B"), "html 正文转义");
  assert.ok(html.content.includes("甲&lt;乙"), "译文同转义");
  assert.equal(html.ext, "en-zh.html");
  assert.equal(pairLabelOf("en"), "英中对照");
  assert.equal(downloadName('a/b:c*d?"e"', "zh-en.md"), "a_b_c_d__e_.zh-en.md");
});

test("buildBilingualDoc（O2）：fidelity_ok=false 的块导出附「待核对」报告，true/null 不附", () => {
  const blocks: Block[] = [
    { id: "p", type: "paragraph", text: "The model has 110M params.", page: 0, bbox: [], section_path: "" },
    { id: "q", type: "paragraph", text: "Clean block.", page: 0, bbox: [], section_path: "" },
    { id: "r", type: "paragraph", text: "Old row.", page: 0, bbox: [], section_path: "" },
  ];
  const trans = {
    p: { text: "该模型有参数。", format_ok: true, fidelity_ok: false,
         fidelity_warnings: [{ code: "number_missing", detail: "110M（源出现 1 次）", severity: "high" }] },
    q: { text: "干净块。", format_ok: true, fidelity_ok: true },
    r: { text: "旧译文。", format_ok: true, fidelity_ok: null },
  };
  const md = buildBilingualDoc("md", { title: "T", blocks, tables: [], trans, transLang: "zh", stamp: "S" });
  assert.ok(md.content.includes("待核对：110M"), md.content);
  assert.equal((md.content.match(/待核对：/g) ?? []).length, 1, "只给 fidelity_ok=false 的块附报告");
  const html = buildBilingualDoc("html", { title: "T", blocks, tables: [], trans, transLang: "zh", stamp: "S" });
  assert.ok(html.content.includes("待核对：110M"));
  assert.equal((html.content.match(/待核对：/g) ?? []).length, 1);
});

test("buildBilingualDoc：表格区 md/html 拼装、公式块缺 latex 回退 text、en→md 扩展名与中英对照标签", () => {
  const blocks: Block[] = [
    { id: "h", type: "heading", text: "A & B", page: 0, bbox: [], section_path: "" },
    { id: "f1", type: "formula", text: "x^2", latex: null, page: 0, bbox: [], section_path: "" },
    { id: "f2", type: "formula", text: "a+b", page: 0, bbox: [], section_path: "" },
    { id: "p", type: "paragraph", text: "正文", page: 0, bbox: [], section_path: "" },
  ];
  const tables = [
    { id: "t1", page: 1, markdown: "| a | b |" },
    { id: "t2", page: 0, markdown: "x & y" },
  ];
  const md = buildBilingualDoc("md", {
    title: "T", blocks, tables, trans: {}, transLang: "en", stamp: "S",
  });
  assert.equal(md.ext, "en-zh.md");
  assert.equal(pairLabelOf("zh"), "中英对照");
  assert.ok(md.content.includes("> 英中对照导出（公式/代码保留英文 LaTeX；未译块仅原文）· S"));
  assert.ok(md.content.includes("$$x^2$$"), "latex 缺失回退 text");
  assert.ok(md.content.includes("$$a+b$$"));
  assert.ok(md.content.includes("## 附：表格（2）"));
  assert.ok(md.content.includes("### 表 t1（p2）"), "page 为 0 基 → 人读 +1");
  assert.ok(md.content.includes("### 表 t2（p1）"));
  assert.ok(md.content.includes("| a | b |"));
  assert.ok(md.content.includes("x & y"), "md 表格不转义");

  const html = buildBilingualDoc("html", {
    title: "T & <x>", blocks, tables, trans: {}, transLang: "zh", stamp: "S",
  });
  assert.equal(html.mime, "text/html;charset=utf-8");
  assert.ok(html.content.includes("<title>T &amp; &lt;x&gt; · 中英对照</title>"));
  assert.ok(html.content.includes("<h1>T &amp; &lt;x&gt;</h1>"));
  assert.ok(html.content.includes("<h2>A &amp; B</h2>"));
  assert.ok(html.content.includes("$$x^2$$"), "html 公式缺 latex 同样回退 text");
  assert.ok(html.content.includes("$$a+b$$"));
  assert.ok(html.content.includes("<h3>表 t1（p2）</h3>"));
  assert.ok(html.content.includes("<h3>表 t2（p1）</h3>"));
  assert.ok(html.content.includes("x &amp; y"), "html 表格 markdown 转义");
});

test("refs-index：中文逗号分组同样逐号映射；缺 text 的块跳过；重复编号只记首个", () => {
  const idx = buildRefsIndex([{ id: "b3", page: 0, text: "见 [13，14] 与 [7, 8]；又 [7]。" } as Block]);
  assert.deepEqual(idx.get(13), ["b3"]);
  assert.deepEqual(idx.get(14), ["b3"]);
  assert.deepEqual(idx.get(7), ["b3"]);
  assert.deepEqual(idx.get(8), ["b3"]);

  const g = buildGlobalRefsIndex([
    { id: "x", page: 1 },                              // text 缺省 → 按空串跳过
    { id: "y", page: 2, text: "见 [2，3] 与 [2]" },
  ]);
  assert.deepEqual(g.get(2), { bid: "y", page: 2 });
  assert.deepEqual(g.get(3), { bid: "y", page: 2 });
  assert.equal(g.has(1), false);
  assert.equal(buildGlobalRefsIndex([]).size, 0);
});
