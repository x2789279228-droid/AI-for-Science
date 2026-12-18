"use client";

/**
 * ui/Toast：渲染全局事件总线（lib/island.tsx）的当前事件。
 * - progress：spinner + 标题，不自动收起（由 emit 方以终态替换）
 * - success / error / info：状态图标 + 标题（+ 说明），按 ttl 自动收起
 * 顶部居中墨黑胶囊；不拦截指针（pointer-events: none）。
 * 读屏播报走**常驻**视觉隐藏 live region（role/aria-live 与内容分离挂载——容器与内容
 * 同时插入时部分读屏会漏报首次事件）；.toast 只承担视觉输出，不再自带 role。
 */
import { useIsland } from "@/lib/island";
import { AlertCircle, CheckCircle, Info } from "@/components/icons";

export default function Toast() {
  const { event } = useIsland();
  return (
    <>
      <div className="sr-only" role={event?.kind === "error" ? "alert" : "status"}
        aria-live="polite">
        {event ? `${event.title}${event.detail ? `：${event.detail}` : ""}` : ""}
      </div>
      {event && (
        <div key={event.id} className="toast" aria-hidden="true">
          {event.kind === "progress" && <span className="toast-spinner" aria-hidden />}
          {event.kind === "success" && <CheckCircle size={16} className="toast-icon ok" />}
          {event.kind === "error" && <AlertCircle size={16} className="toast-icon err" />}
          {event.kind === "info" && <Info size={16} className="toast-icon" />}
          <span className="toast-title">{event.title}</span>
          {event.detail && <span className="toast-detail">{event.detail}</span>}
        </div>
      )}
    </>
  );
}
