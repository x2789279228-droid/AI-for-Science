/**
 * ui/Toast：全局岛事件渲染（lib/island.tsx 的 event 经 Provider 传入）。
 * 覆盖：无事件只挂常驻 live region；progress/success/error/info 四态图标与文案；
 * 错误走 role=alert、其余 role=status；detail 拼接播报；toast 视觉层 aria-hidden。
 */
import { useEffect } from "react";
import { act, render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import Toast from "../Toast";
import { IslandProvider, useIsland } from "@/lib/island";
import type { IslandEmit } from "@/lib/island";

/** 测试驱动器：把 Provider 的 emit 交给用例，由用例主动投放事件。 */
function Harness({ onReady }: { onReady: (emit: (e: IslandEmit) => void) => void }) {
  const { emit } = useIsland();
  useEffect(() => { onReady(emit); }, [emit, onReady]);
  return <Toast />;
}

function renderWithEvent(e?: IslandEmit) {
  let emit: ((e: IslandEmit) => void) | null = null;
  const view = render(
    <IslandProvider>
      <Harness onReady={(fn) => { emit = fn; }} />
    </IslandProvider>,
  );
  if (e) act(() => { emit!(e); });
  return { ...view, emit: emit! };
}

test("无事件时：只渲染常驻 live region（role=status），不出现视觉 toast", () => {
  const { container } = renderWithEvent();
  const live = container.querySelector(".sr-only");
  expect(live).toBeTruthy();
  expect(live!.getAttribute("role")).toBe("status");
  expect(live!.getAttribute("aria-live")).toBe("polite");
  expect(live!.textContent).toBe("");
  expect(container.querySelector(".toast")).toBeNull();
});

test("success 事件：渲染状态图标、标题与说明，视觉层 aria-hidden 且不在读屏播报里重复", () => {
  const { container } = renderWithEvent({ kind: "success", title: "已保存", detail: "论文已入库" });
  const live = container.querySelector(".sr-only")!;
  expect(live.getAttribute("role")).toBe("status");
  expect(live.textContent).toBe("已保存：论文已入库");
  const toast = container.querySelector(".toast")!;
  expect(toast.getAttribute("aria-hidden")).toBe("true");
  expect(toast.querySelector(".toast-title")!.textContent).toBe("已保存");
  expect(toast.querySelector(".toast-detail")!.textContent).toBe("论文已入库");
  expect(toast.querySelector("svg.toast-icon.ok")).toBeTruthy();
  expect(toast.querySelector(".toast-spinner")).toBeNull();
});

test("error 事件：live region 切到 role=alert，渲染错误图标", () => {
  const { container } = renderWithEvent({ kind: "error", title: "解析失败" });
  const live = container.querySelector(".sr-only")!;
  expect(live.getAttribute("role")).toBe("alert");
  expect(live.textContent).toBe("解析失败");
  expect(container.querySelector(".toast .toast-icon.err")).toBeTruthy();
  expect(container.querySelector(".toast .toast-detail")).toBeNull();
});

test("progress 事件：渲染 spinner、无 detail 时不渲染说明；info 事件渲染信息图标", () => {
  const { container, emit } = renderWithEvent({ kind: "progress", title: "解析中", progress: 0.4 });
  expect(container.querySelector(".toast .toast-spinner")).toBeTruthy();
  expect(container.querySelector(".toast .toast-detail")).toBeNull();
  act(() => { emit({ kind: "info", title: "提示", detail: "仅供参考" }); });
  const toast = container.querySelector(".toast")!;
  expect(toast.querySelector("svg.toast-icon")).toBeTruthy();
  expect(toast.querySelector(".toast-spinner")).toBeNull();
  expect(toast.querySelector(".toast-detail")!.textContent).toBe("仅供参考");
  expect(screen.getByText("提示")).toBeTruthy();
});
