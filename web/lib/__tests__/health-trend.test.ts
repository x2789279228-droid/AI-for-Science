/**
 * lib/health-trend.ts 单元测试（健康中心趋势线 / 环比文案）。
 *
 * 运行：cd web && pnpm test:unit
 *
 * 钉住的口径：无总分的快照画空心点并断开折线（不跨缺口连线）；纵轴量程随自动缩放披露；
 * 没有可比基准时如实说明原因而不是显示 0；归因只列影响 ≥0.5 分的维度。
 */
import assert from "node:assert/strict";
import { test } from "vitest";

import { changeLabel, sparkPoints, trendNote } from "../health-trend.ts";

const TITLES = { grounded: "回答可信", performance: "性能" };

const snap = (date: string, total: number | null) => ({ date, total });

test("sparkPoints：空历史 → 无点无段，量程回退 0–1", () => {
  const s = sparkPoints([]);
  assert.equal(s.points.length, 0);
  assert.equal(s.segments.length, 0);
  assert.equal(s.lo, 0);
  assert.equal(s.hi, 1);
});

test("sparkPoints：单点居中；x 按序等距", () => {
  const one = sparkPoints([snap("2026-12-22", 0.9)]);
  assert.equal(one.points[0].x, 120);            // width/2
  assert.deepEqual(one.segments, [["120,22"]]);   // 量程撑到 0.83–0.97 后居中
  const s = sparkPoints([snap("d1", 0.8), snap("d2", 0.9), snap("d3", 0.85)], 240, 44);
  assert.deepEqual(s.points.map((p) => p.x), [4, 120, 236]);
  // 量程 = [min−0.02, max+0.02] = [0.78, 0.92]；y 越大分越低
  assert.ok(Math.abs(s.lo - 0.78) < 1e-9);
  assert.ok(Math.abs(s.hi - 0.92) < 1e-9);
  assert.ok(s.points[1].y! < s.points[0].y!);
  assert.ok(s.points[2].y! > s.points[1].y! && s.points[2].y! < s.points[0].y!);
});

test("sparkPoints：量程窄于 10 分时以中点撑开，且不越出 0–1", () => {
  const flat = sparkPoints([snap("d1", 0.9), snap("d2", 0.91)]);
  assert.ok(Math.abs(flat.hi - flat.lo - 0.14) < 1e-9);      // 0.1 + 两侧 0.02
  const top = sparkPoints([snap("d1", 0.99), snap("d2", 1.0)]);
  assert.equal(top.hi, 1);
  assert.ok(top.lo < 0.99);
});

test("sparkPoints：无总分的快照是空心点并断开折线", () => {
  const s = sparkPoints([
    { ...snap("d1", 0.9), insufficient: false },
    { ...snap("d2", null), insufficient: true },
    { ...snap("d3", 0.86), insufficient: false },
    { ...snap("d4", null), greyed: true },
    { ...snap("d5", 0.84), insufficient: false },
  ]);
  assert.deepEqual(s.points.map((p) => p.y === null), [false, true, false, true, false]);
  assert.equal(s.segments.length, 3);                       // 三段，不跨缺口
  assert.ok(s.points[1].x > s.points[0].x && s.points[2].x > s.points[1].x);
});

test("changeLabel：有基准 → 带符号的环比 + 归因；无基准 → 原因", () => {
  const label = changeLabel({
    delta: -0.06, regression: true, ref_date: "2026-12-15",
    drivers: [{ key: "grounded", delta_value: -0.15, impact: -0.03 },
              { key: "performance", delta_value: -0.1, impact: -0.01 },
              { key: "parse", delta_value: -0.01, impact: -0.0015 }],
  }, TITLES);
  assert.equal(label, "较 2026-12-15 −6.0（主要来自 回答可信、性能）");   // parse 影响 <0.5 分不列
  assert.equal(changeLabel({ delta: 0.02, regression: false, ref_date: "x" }, TITLES), "较 x +2.0");
  assert.equal(changeLabel({ delta: null, regression: false, reason: "上线未满 7 天，暂无环比基准" }, TITLES),
               "上线未满 7 天，暂无环比基准");
  assert.equal(changeLabel(null, TITLES), null);
  assert.equal(changeLabel({ delta: 0, regression: false, ref_date: "d" }, TITLES), "较 d ±0.0");
});

test("trendNote：披露有分天数与纵轴量程", () => {
  const s = sparkPoints([snap("d1", 0.8), snap("d2", 0.9)]);
  const note = trendNote(s, { delta: -0.01, regression: false, ref_date: "d0" }, TITLES);
  assert.equal(note, "近 2 天有总分 · 纵轴 78–92 · 较 d0 −1.0");
  assert.match(trendNote(sparkPoints([]), null, TITLES), /暂无历史快照/);
  assert.match(trendNote(sparkPoints([snap("d1", null)]), null, TITLES), /均无总分/);
});
