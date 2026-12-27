/**
 * chat/ChartCard：chart_spec 声明式图表的纯 SVG 渲染（bar / line / pie）。
 * 覆盖：标题与类型行、坐标轴与 provenance 文案；bar 柱数/负值省略与警示/零基线；
 * line 折线与点；pie 环形扇区与中心合计/百分比；类数截断（12/8）、长标签旋转与截字；
 * fmt 千位缩写；title 缺省回落「数据图表」；空数据不崩。
 */
import { render } from "@testing-library/react";
import { expect, test } from "vitest";

import ChartCard from "../ChartCard";
import type { ChartSpec } from "@/lib/api";

const specOf = (over: Partial<ChartSpec> = {}): ChartSpec => ({
  type: "bar", title: "模型对比", x_label: "模型", y_label: "准确率",
  data: [{ label: "A", value: 80 }, { label: "B", value: 60 }], ...over,
});

test("bar：标题/类型行、role=img 与 aria-label、每根柱的 <title> 悬停文案、横纵轴文案；无 provenance 不出现来源", () => {
  const { container } = render(<ChartCard spec={specOf()} />);
  const title = container.querySelector(".artifact-title")!;
  expect(title.textContent).toBe("模型对比（bar · chart_spec 声明式下发）");
  const svg = container.querySelector("svg.chart-svg")!;
  expect(svg.getAttribute("role")).toBe("img");
  expect(svg.getAttribute("aria-label")).toBe("模型对比");
  expect(svg.querySelectorAll("rect").length).toBe(2);
  expect([...svg.querySelectorAll("title")].map((t) => t.textContent)).toEqual(["A：80", "B：60"]);
  const axis = container.querySelector(".chart-axis")!.textContent!;
  expect(axis).toContain("横轴「模型」 · 纵轴「准确率」");
  expect(axis).not.toContain("来源");
});

test("provenance：页码缺省为 1、table_id 缺省为空、skipped_rows 为 0 时不出现剔除说明", () => {
  const { container, rerender } = render(
    <ChartCard spec={specOf({ provenance: { paper_id: "p1", page: 3, table_id: "T2", skipped_rows: 2 } })} />,
  );
  expect(container.querySelector(".chart-axis")!.textContent)
    .toContain(" · 来源 p3 表T2 · 非数值行已剔除 2");

  rerender(<ChartCard spec={specOf({ provenance: { paper_id: "p1", table_id: "", skipped_rows: 0 } })} />);
  const axis = container.querySelector(".chart-axis")!.textContent!;
  expect(axis).toContain(" · 来源 p1 表");
  expect(axis).not.toContain("剔除");

  // page 有值、table_id 缺省：显示「来源 p2 表」
  rerender(<ChartCard spec={specOf({ provenance: { paper_id: "p1", page: 2 } })} />);
  expect(container.querySelector(".chart-axis")!.textContent).toContain(" · 来源 p2 表");
});

test("bar 负值：省略负值柱并在图内与 aria-label 标注个数；最大值只按非负值取", () => {
  const { container } = render(
    <ChartCard spec={specOf({
      title: "增长",
      data: [{ label: "A", value: -5 }, { label: "B", value: 10 }, { label: "C", value: -2 }],
    })} />,
  );
  const svg = container.querySelector("svg")!;
  expect(svg.querySelectorAll("rect").length).toBe(1);
  expect(svg.getAttribute("aria-label")).toBe("增长（2 个负值未绘制）");
  const texts = [...svg.querySelectorAll("text")].map((t) => t.textContent);
  expect(texts).toContain("含 2 个负值未绘制（零基线柱图不表示负值）");
});

test("fmt 与刻度：千位值折算为 k；三档刻度 0 / 半程 / 最大值；零基线加深", () => {
  const { container } = render(
    <ChartCard spec={specOf({ data: [{ label: "A", value: 1500 }] })} />,
  );
  const texts = [...container.querySelectorAll("svg text")].map((t) => t.textContent);
  expect(texts).toContain("0");
  expect(texts).toContain("750");
  expect(texts).toContain("1.5k");
  // 0 / 0.5 / 1 三档各一条网格线 + 零基线一条
  expect(container.querySelectorAll("svg line").length).toBe(4);
});

test("line：渲染 polyline 与每点 circle（不出现柱 rect），点悬停文案与柱图一致", () => {
  const { container } = render(
    <ChartCard spec={specOf({ type: "line", title: "趋势", data: [{ label: "2019", value: 5 }, { label: "2020", value: 9 }, { label: "2021", value: 7 }] })} />,
  );
  const svg = container.querySelector("svg")!;
  expect(svg.querySelectorAll("rect").length).toBe(0);
  expect(svg.querySelectorAll("polyline").length).toBe(1);
  expect(svg.querySelectorAll("circle").length).toBe(3);
  const pts = svg.querySelector("polyline")!.getAttribute("points")!.trim().split(/\s+/);
  expect(pts.length).toBe(3);
  expect([...svg.querySelectorAll("title")].map((t) => t.textContent))
    .toEqual(["2019：5", "2020：9", "2021：7"]);
});

test("pie：环形扇区按绝对值占比生成 dasharray、中心显示合计、<title> 带百分比，最多 8 片", () => {
  const { container } = render(
    <ChartCard spec={specOf({ type: "pie", title: "构成", data: [{ label: "A", value: 30 }, { label: "B", value: 70 }] })} />,
  );
  const svg = container.querySelector("svg.chart-svg-donut")!;
  expect(svg.getAttribute("role")).toBe("img");
  expect(svg.getAttribute("aria-label")).toBe("构成");
  const circles = [...svg.querySelectorAll("circle")];
  expect(circles.length).toBe(2);
  expect(circles[0].getAttribute("stroke-dasharray")).toMatch(/^\d+(\.\d+)? \d+(\.\d+)?$/);
  expect(circles[0].getAttribute("transform")).toBe("rotate(-90 120 95)");
  expect([...svg.querySelectorAll("title")].map((t) => t.textContent))
    .toEqual(["A：30（30%）", "B：70（70%）"]);
  expect(svg.querySelector("text")!.textContent).toBe("100");

  const many = render(
    <ChartCard spec={specOf({ type: "pie", data: Array.from({ length: 10 }, (_, i) => ({ label: `L${i}`, value: 1 })) })} />,
  );
  expect(many.container.querySelectorAll("circle").length).toBe(8);
  expect(many.container.querySelector("svg text")!.textContent).toBe("8");
});

test("超长数据：直角坐标最多画 12 类，标签截到 10 字；长标签且类数 >5 时横轴文字旋转 -24°", () => {
  const many = Array.from({ length: 14 }, (_, i) => ({ label: `very-long-label-${i}`, value: i + 1 }));
  const { container } = render(<ChartCard spec={specOf({ data: many })} />);
  const svg = container.querySelector("svg")!;
  expect(svg.querySelectorAll("rect").length).toBe(12);
  const axisTexts = [...svg.querySelectorAll("text")].filter((t) => t.textContent!.startsWith("very-long"));
  expect(axisTexts.length).toBe(12);
  expect(axisTexts[0].textContent).toBe("very-long-");
  expect(axisTexts[0].getAttribute("transform")).toMatch(/^rotate\(-24 /);
  expect(axisTexts[0].getAttribute("text-anchor")).toBe("end");

  // 类数 ≤5 即使标签长也不旋转
  const few = render(<ChartCard spec={specOf({ data: [{ label: "very-long-label", value: 1 }] })} />);
  const t = [...few.container.querySelectorAll("svg text")].find((x) => x.textContent === "very-long-")!;
  expect(t.getAttribute("transform")).toBeNull();
  expect(t.getAttribute("text-anchor")).toBe("middle");
});

test("缺省标题回落「数据图表」；空数据不崩溃并画出空坐标系", () => {
  const { container } = render(
    <ChartCard spec={specOf({ title: "", data: [], x_label: "x", y_label: "y" })} />,
  );
  expect(container.querySelector(".artifact-title b")!.textContent).toBe("数据图表");
  const svg = container.querySelector("svg")!;
  expect(svg.getAttribute("aria-label")).toBe("数据图表");
  expect(svg.querySelectorAll("rect").length).toBe(0);

  const emptyPie = render(<ChartCard spec={specOf({ type: "pie", title: "", data: [] })} />);
  expect(emptyPie.container.querySelector("svg")!.getAttribute("aria-label")).toBe("数据图表");
  expect(emptyPie.container.querySelector("svg text")!.textContent).toBe("0");
});
