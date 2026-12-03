"use client";

/**
 * ui/Toast：渲染全局事件总线（lib/island.tsx）的当前事件。
 * - progress：spinner + 标题，不自动收起（由 emit 方以终态替换）
 * - success / error / info：状态图标 + 标题（+ 说明），按 ttl 自动收起
 * 顶部居中墨黑胶囊；不拦截指针（pointer-events: none）。
 */
import { useIsland } from "@/lib/island";
import { AlertCircle, CheckCircle, Info } from "@/components/icons";

export default function Toast() {
  const { event } = useIsland();
  if (!event) return null;
  return (
    <div key={event.id} className="toast"
      role={event.kind === "error" ? "alert" : "status"} aria-live="polite">
      {event.kind === "progress" && <span className="toast-spinner" aria-hidden />}
      {event.kind === "success" && <CheckCircle size={16} className="toast-icon ok" />}
      {event.kind === "error" && <AlertCircle size={16} className="toast-icon err" />}
      {event.kind === "info" && <Info size={16} className="toast-icon" />}
      <span className="toast-title">{event.title}</span>
      {event.detail && <span className="toast-detail">{event.detail}</span>}
    </div>
  );
}
