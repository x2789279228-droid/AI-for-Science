/**
 * ui/ConfirmDialog：Radix Dialog 驱动的确认弹窗（触发式 / 受控式两种用法）。
 * 覆盖：触发式开关与确认回调、受控式 onOpenChange、danger 样式、confirmLabel/desc 缺省、
 * Esc 关闭、children 充当触发器、无触发器时不可开。
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import ConfirmDialog from "../ConfirmDialog";

test("触发式：点击 trigger 打开对话框，标题/描述/按钮齐全，点击确认调用 onConfirm 并关闭", async () => {
  const onConfirm = vi.fn();
  render(
    <ConfirmDialog trigger={<button type="button">删除</button>} title="确认删除"
      desc="此操作不可恢复" confirmLabel="删除" danger onConfirm={onConfirm} />,
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "删除" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog.textContent).toContain("确认删除");
  expect(dialog.textContent).toContain("此操作不可恢复");
  const confirm = screen.getByRole("button", { name: "删除" });
  // 触发按钮与确认按钮同名，取弹窗内的那枚
  const buttons = screen.getAllByRole("button", { name: "删除" });
  const confirmBtn = buttons.find((b) => b.classList.contains("danger"))!;
  expect(confirmBtn).toBeTruthy();
  expect(confirm).toBeTruthy();
  fireEvent.click(confirmBtn);
  // Radix 的 Close 先触发 onOpenChange(false)，onConfirm 由按钮自身 onClick 调用
  expect(onConfirm).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("受控式：open=true 直接展示，点击取消通知 onOpenChange(false) 且不调用 onConfirm；确认按钮默认文案「确认」、无 danger", () => {
  const onConfirm = vi.fn();
  const onOpenChange = vi.fn();
  render(
    <ConfirmDialog open onOpenChange={onOpenChange} title="继续？"
      onConfirm={onConfirm} />,
  );
  expect(screen.getByRole("dialog").textContent).toContain("继续？");
  expect(screen.queryByText("此操作不可恢复")).toBeNull();
  const confirm = screen.getByRole("button", { name: "确认" });
  expect(confirm.className).toBe("btn");
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(onOpenChange).toHaveBeenCalledWith(false);
  expect(onConfirm).not.toHaveBeenCalled();
  fireEvent.click(confirm);
  expect(onConfirm).toHaveBeenCalledTimes(1);
  expect(onOpenChange).toHaveBeenCalledWith(false);
});

test("受控式 open=false：不渲染对话框内容（即使传了 trigger 也不展示）", () => {
  render(
    <ConfirmDialog open={false} onOpenChange={() => {}} trigger={<button type="button">打开</button>}
      title="隐藏" onConfirm={() => {}} />,
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByText("隐藏")).toBeNull();
});

test("children 作为触发内容：点击时把开合意图交给 onOpenChange（父级未回填 open 时保持关闭）", () => {
  const onOpenChange = vi.fn();
  render(
    <ConfirmDialog onOpenChange={onOpenChange} title="用 children 当触发器"
      onConfirm={() => {}}>
      点我
    </ConfirmDialog>,
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(screen.getByText("点我"));
  expect(onOpenChange).toHaveBeenCalledWith(true);
  // 父级没有把 open 置真：对话框不应自行打开
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("非受控 children 触发：打开后按 Esc 关闭（onConfirm 不调用）", async () => {
  const onConfirm = vi.fn();
  render(
    <ConfirmDialog title="确认操作" onConfirm={onConfirm}>打开确认</ConfirmDialog>,
  );
  fireEvent.click(screen.getByText("打开确认"));
  const dialog = await screen.findByRole("dialog");
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(onConfirm).not.toHaveBeenCalled();
});

describe("无触发器", () => {
  test("既无 trigger 也无 children：不渲染触发按钮，受控 open 仍可展示内容", () => {
    render(<ConfirmDialog open onOpenChange={() => {}} title="无触发器" onConfirm={() => {}} />);
    expect(screen.getByRole("dialog").textContent).toContain("无触发器");
    expect(screen.queryByText("取消")).toBeTruthy();
  });
});
