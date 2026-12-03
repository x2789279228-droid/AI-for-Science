"use client";

/**
 * ui/ConfirmDialog：Radix Dialog 驱动的确认弹窗（替换 window.confirm）。
 * - 原生弹窗不可定制样式、阻断主线程、无焦点管理；Radix 提供焦点圈定 / Esc / aria
 * - 两种用法：
 *     触发式：<ConfirmDialog trigger={ <button/> } title danger onConfirm={...} />
 *     受控式：<ConfirmDialog open={bool} onOpenChange={setOpen} title ... onConfirm={...} />
 *     （菜单项里发起的确认必须用受控式——菜单卸载时触发式弹窗会跟着卸载）
 */
import * as Dialog from "@radix-ui/react-dialog";
import { ReactNode, useState } from "react";

export default function ConfirmDialog({
  trigger, children, title, desc, confirmLabel = "确认", danger, onConfirm,
  open: controlledOpen, onOpenChange,
}: {
  trigger?: ReactNode;
  children?: ReactNode;          // 缺省 trigger 时作为触发内容
  title: string;
  desc?: string;
  confirmLabel?: string;
  danger?: boolean;
  onConfirm: () => void;
  /** 受控开合（可选）；不传则由触发器自管。 */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const [uncontrolled, setUncontrolled] = useState(false);
  const open = controlledOpen ?? uncontrolled;
  const setOpen = onOpenChange ?? setUncontrolled;
  const hasTrigger = !!trigger || !!children;
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      {hasTrigger && (
        <Dialog.Trigger asChild>{trigger ?? <span>{children}</span>}</Dialog.Trigger>
      )}
      <Dialog.Portal>
        <Dialog.Overlay className="ui-overlay" />
        <Dialog.Content className="ui-dialog">
          <Dialog.Title className="ui-dialog-title">{title}</Dialog.Title>
          {desc && <Dialog.Description className="ui-dialog-desc">{desc}</Dialog.Description>}
          <div className="ui-dialog-acts">
            <Dialog.Close asChild>
              <button type="button" className="btn ghost">取消</button>
            </Dialog.Close>
            <Dialog.Close asChild>
              <button type="button"
                className={`btn${danger ? " danger" : ""}`}
                onClick={() => onConfirm()}>
                {confirmLabel}
              </button>
            </Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
