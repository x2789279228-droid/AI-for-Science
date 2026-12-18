"use client";

/** 受控确认对话框（R12 自 reader 页逐字迁出）：
 *  window.confirm 的 Promise 化替代——askConfirm(opts) 返回 Promise<boolean>，
 *  settleConfirm 承接点击结果（与原同步返回值语义一致）。 */
import { useCallback, useRef, useState } from "react";

export function useConfirmDialog() {
  const [confirmState, setConfirmState] = useState<{
    title: string; desc: string; confirmLabel?: string; danger?: boolean;
  } | null>(null);
  const confirmResolveRef = useRef<((ok: boolean) => void) | null>(null);
  const askConfirm = useCallback((opts: {
    title: string; desc: string; confirmLabel?: string; danger?: boolean;
  }) => new Promise<boolean>((resolve) => {
    confirmResolveRef.current = resolve;
    setConfirmState(opts);
  }), []);
  const settleConfirm = useCallback((ok: boolean) => {
    confirmResolveRef.current?.(ok);
    confirmResolveRef.current = null;
    setConfirmState(null);
  }, []);

  return { confirmState, askConfirm, settleConfirm };
}
