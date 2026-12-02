"use client";

/** 全局空态规范：icon + 标题 + 描述 + 可选行动按钮。v3 去皮肤插画（plain 文本空态）。 */
import type { ReactNode } from "react";

export default function EmptyState({ icon, title, desc, action }: {
  icon?: ReactNode;
  title: string;
  desc?: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      {icon && <div style={{ width: 46, height: 46, borderRadius: "var(--radius-lg)",
        background: "var(--accent-soft)", color: "var(--accent)", display: "flex",
        alignItems: "center", justifyContent: "center" }}>{icon}</div>}
      <b>{title}</b>
      {desc && <p className="kv" style={{ maxWidth: 380 }}>{desc}</p>}
      {action}
    </div>
  );
}
