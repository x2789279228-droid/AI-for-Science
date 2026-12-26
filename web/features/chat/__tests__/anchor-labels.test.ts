/**
 * features/chat/anchor-labels.ts 单元测试（V7 方针：证据卡来源标签 + 表格格子定位）。
 *
 * 钉住口径：source_label 五类人读映射、旧锚点（无 source_label）按 kind 兜底、
 * 格子定位行的人读 +1 口径与回退如实文案、缺字段不出定位行。
 */
import assert from "node:assert/strict";
import { test } from "vitest";

import {
  cellLocText, cellLocTip, READOUT_TIP, sourceLabelOf,
} from "@/features/chat/anchor-labels";

test("sourceLabelOf：五类 source_label 逐字映射", () => {
  assert.equal(sourceLabelOf({ source_label: "caption" }), "图注");
  assert.equal(sourceLabelOf({ source_label: "vlm_readout" }), "模型读数");
  assert.equal(sourceLabelOf({ source_label: "table" }), "表格");
  assert.equal(sourceLabelOf({ source_label: "formula" }), "公式");
  assert.equal(sourceLabelOf({ source_label: "text" }), "正文");
});

test("sourceLabelOf：旧锚点（无 source_label）按 kind 兜底；推不出 → 空串（不出芯片）", () => {
  assert.equal(sourceLabelOf({ kind: "figure" }), "图注");
  assert.equal(sourceLabelOf({ kind: "table" }), "表格");
  assert.equal(sourceLabelOf({ kind: "formula" }), "公式");
  assert.equal(sourceLabelOf({ kind: "paragraph" }), "");
  assert.equal(sourceLabelOf({}), "");
  assert.equal(sourceLabelOf(null), "");
  assert.equal(sourceLabelOf(undefined), "");
});

test("READOUT_TIP：含模型读数标记的悬停提示（读数不作数值依据）", () => {
  assert.ok(READOUT_TIP.includes("含模型读数"));
  assert.ok(READOUT_TIP.includes("不作数值依据"));
});

test("cellLocText：0 基行列 → 人读 +1；带 cell_text 时拼在冒号后", () => {
  assert.equal(cellLocText({ cell_row: 2, cell_col: 1, cell_text: "41.0" }),
    "第 3 行 · 第 2 列：41.0");
  assert.equal(cellLocText({ cell_row: 0, cell_col: 0 }), "第 1 行 · 第 1 列",
    "无 cell_text 也出定位行（只报行列）");
  assert.equal(cellLocText({ cell_row: 0, cell_col: 0, cell_text: "" }), "第 1 行 · 第 1 列",
    "空串 cell_text 视同缺省");
});

test("cellLocText：cell_anchor_fallback → 如实改说「格子未精确」，不假装精确", () => {
  assert.equal(cellLocText({ cell_anchor_fallback: true, cell_row: 1, cell_col: 2 }),
    "已定位到表格区域（格子未精确）", "回退标记优先于行列");
});

test("cellLocText：缺字段/非表格锚点 → null（不渲染该行）", () => {
  assert.equal(cellLocText({}), null);
  assert.equal(cellLocText({ cell_row: 1 }), null, "缺 col 不出半截定位");
  assert.equal(cellLocText({ source_label: "text" }), null);
  assert.equal(cellLocText(null), null);
  assert.equal(cellLocText(undefined), null);
});

test("cellLocTip：精确命中与回退两种口径的悬停说明都可读", () => {
  assert.ok(cellLocTip({ cell_row: 0, cell_col: 0 })?.includes("格子级定位"));
  assert.ok(cellLocTip({ cell_anchor_fallback: true })?.includes("未精确"));
  assert.equal(cellLocTip(null), undefined);
});
