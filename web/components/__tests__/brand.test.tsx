/**
 * components/brand：月面品牌资产（Seal 印章 / Wordmark 字标 / HeroMoon 首页月面）。
 * 覆盖：Seal 尺寸分档圆角、className 拼接、令牌填充与路径变换；Wordmark 无障碍语义（默认可读 /
 * decorative 纯装饰）与字面；HeroMoon 渐变 id 唯一、12 个环形山、描边环引用渐变、隐藏语义。
 */
import { render } from "@testing-library/react";
import { describe, expect, test } from "vitest";

import { HeroMoon, Seal, Wordmark } from "../brand";

describe("Seal", () => {
  test("默认尺寸 26：rx=7.5、viewBox 0 0 32 32、aria-hidden、墨/纸令牌填充与居中变换", () => {
    const { container } = render(<Seal />);
    const svg = container.querySelector("svg.seal")!;
    expect(svg.getAttribute("width")).toBe("26");
    expect(svg.getAttribute("height")).toBe("26");
    expect(svg.getAttribute("viewBox")).toBe("0 0 32 32");
    expect(svg.getAttribute("aria-hidden")).toBe("true");
    expect(svg.getAttribute("focusable")).toBe("false");
    const rect = svg.querySelector("rect")!;
    expect(rect.getAttribute("rx")).toBe("7.5");
    expect(rect.getAttribute("style")).toContain("fill: var(--ink)");
    const path = svg.querySelector("path")!;
    expect(path.getAttribute("style")).toContain("fill: var(--surface)");
    expect(path.getAttribute("transform")).toMatch(/^translate\([\d.-]+ [\d.-]+\) scale\(0\.0205\)$/);
  });

  test("圆角随尺寸分档：≤18→5、≤22→6、≤28→7.5、更大→8.5；className 追加在 seal 之后", () => {
    const cases: Array<[number, string]> = [[18, "5"], [19, "6"], [22, "6"], [23, "7.5"], [30, "8.5"]];
    for (const [size, rx] of cases) {
      const v = render(<Seal size={size} className="extra" />);
      const svg = v.container.querySelector("svg")!;
      expect(svg.getAttribute("class")).toBe("seal extra");
      expect(svg.querySelector("rect")!.getAttribute("rx")).toBe(rx);
      v.unmount();
    }
  });
});

describe("Wordmark", () => {
  test("默认可读：role=img + aria-label=Meridian，字面文本为 Merıdan", () => {
    const { container } = render(<Wordmark className="wm-sm" />);
    const root = container.querySelector("span.wm.wm-sm")!;
    expect(root.getAttribute("role")).toBe("img");
    expect(root.getAttribute("aria-label")).toBe("Meridian");
    const serif = root.querySelector(".wm-serif")!;
    expect(serif.getAttribute("aria-hidden")).toBe("true");
    expect(serif.textContent).toBe("Merıdan");
    expect(serif.querySelectorAll(".wm-dot").length).toBe(2);
  });

  test("decorative：纯装饰（aria-hidden，不带 role/aria-label）", () => {
    const { container } = render(<Wordmark decorative />);
    const root = container.querySelector("span.wm")!;
    expect(root.getAttribute("aria-hidden")).toBe("true");
    expect(root.getAttribute("role")).toBeNull();
    expect(root.getAttribute("aria-label")).toBeNull();
  });
});

describe("HeroMoon", () => {
  test("320 视口、aria-hidden、唯一渐变 id 被描边环引用；12 个环形山 + 底圆 + 描边环", () => {
    const { container } = render(<HeroMoon />);
    const svg = container.querySelector("svg.hmoon")!;
    expect(svg.getAttribute("viewBox")).toBe("0 0 320 320");
    expect(svg.getAttribute("width")).toBe("320");
    expect(svg.getAttribute("aria-hidden")).toBe("true");
    expect(svg.getAttribute("focusable")).toBe("false");
    const grad = svg.querySelector("linearGradient")!;
    expect(grad.id).toMatch(/^moon-limb-[a-zA-Z0-9]+$/);
    const stops = [...grad.querySelectorAll("stop")];
    expect(stops.map((s) => s.getAttribute("stop-color"))).toEqual([
      "var(--moon-limb)", "var(--moon-limb)",
    ]);
    expect(stops[1].getAttribute("stop-opacity")).toBe("0");
    const circles = [...svg.querySelectorAll("circle")];
    expect(circles.length).toBe(14);   // 12 环形山 + 月面底圆 + 描边环
    expect(svg.querySelector("g circle")!.getAttribute("r")).toBe("34");
    const base = circles[0];
    expect(base.getAttribute("r")).toBe("140");
    expect(base.getAttribute("style")).toContain("fill: var(--moon-base)");
    const ring = circles[circles.length - 1];
    expect(ring.getAttribute("fill")).toBe("none");
    expect(ring.getAttribute("r")).toBe("128");
    expect(ring.getAttribute("stroke")).toBe(`url(#${grad.id})`);
    expect(ring.getAttribute("stroke-width")).toBe("24");
    const g = svg.querySelector("g")!;
    expect(g.children.length).toBe(12);
    expect(g.getAttribute("style")).toContain("fill: var(--moon-crater)");
  });
});
