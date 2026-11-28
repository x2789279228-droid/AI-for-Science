"use client";

/**
 * ui/ConfirmDialog（子午星图 P0 完整版）：Radix Dialog 驱动的确认弹窗。
 * - 替换 window.confirm（原生弹窗不可定制样式、阻断主线程、无焦点管理）
 * - shadcn 风格：令牌化样式 + Radix 无障碍（焦点圈定 / Esc / aria）
 * - 用法：<ConfirmDialog open trigger={...} title danger onConfirm={...} />
 */
import * as Dialog from "@radix-ui/react-dialog";
import { ReactNode, useState } from "react";

export default function ConfirmDialog({
  trigger, children, title, desc, confirmLabel = "确认", danger, onConfirm,
}: {
  trigger?: ReactNode;
  children?: ReactNode;          // 缺省 trigger 时作为受控内容（外层自管 open）
  title: string;
  desc?: string;
  confirmLabel?: string;
  danger?: boolean;
  onConfirm: () => void;
}) {
  const [open, setOpen] = useState(false);
  const triggerNode = trigger ?? <span>{children}</span>;
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger asChild>{triggerNode}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="cmdk-overlay" style={{ zIndex: 95 }} />
        <Dialog.Content className="ui-dialog" style={{ zIndex: 96 }}>
          <Dialog.Title className="ui-dialog-title">{title}</Dialog.Title>
          {desc && <Dialog.Description className="ui-dialog-desc">{desc}</Dialog.Description>}
          <div className="ui-dialog-acts">
            <Dialog.Close asChild>
              <button type="button" className="btn ghost">取消</button>
            </Dialog.Close>
            <Dialog.Close asChild>
              <button type="button"
                className={`btn ${danger ? "danger" : "primary"}`}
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
