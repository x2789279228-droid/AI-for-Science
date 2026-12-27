/**
 * components/icons.tsx 参数化冒烟测试（护栏：防某个图标被改坏导致整页渲染崩）。
 * 枚举全部导出（47 个：44 个图标 + Pencil / AlertCircle / ChevronDown 三个同形别名）：
 * - 导出面完整、全部是组件函数、同形别名与本体同一引用；
 * - 每个图标渲染出唯一 <svg>，带绘图子元素；默认 size=16 / 描边 2 / viewBox 24 网格 /
 *   fill=none / stroke=currentColor / 圆头圆角；按实现 a11y 约定固定 aria-hidden=true（无 title）；
 * - 自定义 size / className / style 生效：size>16 描边降为 1.8，size=16 仍为 2；
 * - 不抛异常。
 */
import { cleanup, render } from "@testing-library/react";
import type { CSSProperties, ReactElement } from "react";
import { describe, expect, it } from "vitest";
import * as Icons from "@/components/icons";

type IconProps = { size?: number; className?: string; style?: CSSProperties };
type IconComponent = (p: IconProps) => ReactElement;

const EXPECTED_EXPORTS = [
  "Activity", "Alert", "AlertCircle", "ArrowDown", "ArrowLeft", "ArrowRight", "Chat",
  "Check", "CheckCircle", "ChevronDown", "ChevronRight", "Clock", "Columns", "Compass",
  "Copy", "Eye", "FileText", "GitBranch", "Graph", "Info", "Judge", "Languages", "Layers",
  "Library", "List", "Maximize", "More", "PanelLeft", "PanelRight", "Pause", "Pen", "Pencil",
  "Pin", "Play", "Plus", "Reader", "Refresh", "RotateCcw", "Search", "Send", "Spark", "Stop",
  "ThumbsDown", "ThumbsUp", "Trash", "Upload", "X",
].sort();

const entries = Object.entries(Icons).sort(([a], [b]) => a.localeCompare(b)) as
  Array<[string, IconComponent]>;

describe("icons 导出面", () => {
  it("导出清单与实现一致（47 个），全部为组件函数；同形别名与本体同一引用", () => {
    expect(entries.map(([name]) => name)).toEqual(EXPECTED_EXPORTS);
    expect(entries).toHaveLength(47);
    for (const [name, Comp] of entries) {
      expect(typeof Comp, `${name} 应为组件函数`).toBe("function");
    }
    expect(Icons.Pencil).toBe(Icons.Pen);
    expect(Icons.AlertCircle).toBe(Icons.Alert);
    expect(Icons.ChevronDown).toBe(Icons.ArrowDown);
  });
});

describe.each(entries)("icons 冒烟：%s", (name, Icon) => {
  it("默认渲染单 svg + 绘图子元素 + aria-hidden 约定；size/className/style 生效且不抛", () => {
    // 默认形态（不传 props）
    const def = render(<Icon />);
    const svgs = def.container.querySelectorAll("svg");
    expect(svgs).toHaveLength(1);
    const svg = svgs[0] as SVGSVGElement;
    expect(svg.getAttribute("width")).toBe("16");
    expect(svg.getAttribute("height")).toBe("16");
    expect(svg.getAttribute("viewBox")).toBe("0 0 24 24");
    expect(svg.getAttribute("fill")).toBe("none");
    expect(svg.getAttribute("stroke")).toBe("currentColor");
    expect(svg.getAttribute("stroke-width")).toBe("2");       // size<=16 → 描边 2
    expect(svg.getAttribute("stroke-linecap")).toBe("round");
    expect(svg.getAttribute("stroke-linejoin")).toBe("round");
    expect(svg.getAttribute("aria-hidden")).toBe("true");    // 实现约定：装饰性图标固定 aria-hidden
    expect(svg.querySelector("title")).toBeNull();           // 不渲染 <title>
    expect(svg.children.length).toBeGreaterThan(0);          // 真空 svg 视为改坏
    def.unmount();

    // 自定义 props：size=24 → 描边 1.8；className / style 透传
    const custom = render(<Icon size={24} className="my-icon" style={{ color: "red" }} />);
    const big = custom.container.querySelector("svg") as SVGSVGElement;
    expect(big.getAttribute("width")).toBe("24");
    expect(big.getAttribute("height")).toBe("24");
    expect(big.getAttribute("stroke-width")).toBe("1.8");
    expect(big.classList.contains("my-icon")).toBe(true);
    expect(big.style.color).toBe("red");
    custom.unmount();

    // 边界：size=16 仍为 2，size=17 降为 1.8
    const edge16 = render(<Icon size={16} />);
    expect(edge16.container.querySelector("svg")!.getAttribute("stroke-width")).toBe("2");
    cleanup();
    const edge17 = render(<Icon size={17} />);
    expect(edge17.container.querySelector("svg")!.getAttribute("stroke-width")).toBe("1.8");
    cleanup();
  });
});
