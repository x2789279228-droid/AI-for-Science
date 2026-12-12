"use client";

/** 文献行（R14 自 app/library/page.tsx 逐字迁出）：同族预警横幅（三态决策 +
 *  含金量 chips + 差异链接）/ 行内重命名 / 解析进度 / 动作列（阅读/问答/取消/
 *  重命名/重解析/删除）。 */
import { Fragment } from "react";
import Link from "next/link";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import { Alert, ChevronDown, ChevronRight, Refresh } from "@/components/icons";
import type { DedupAlert, FamilyGroup, Job, Paper } from "@/lib/api";
import type { QueueItem } from "@/features/library/useLibrary";

const BREAKDOWN_LABELS: Record<string, string> = {
  title: "标题", vector: "摘要向量", author: "作者", minhash: "正文指纹",
  rerank: "精排", llm: "LLM复核", containment: "包含度", ngram: "字符n-gram", year: "年份",
};

export interface PaperRowProps {
  p: Paper;
  isGeneral: boolean;
  jobs: Record<string, Job>;
  paperJob: Record<string, string>;
  busyId: string;
  renameId: string;
  renameText: string;
  setRenameText: (t: string) => void;
  onDecide: (p: Paper, alert: DedupAlert, decision: "cover" | "keep" | "coexist") => void;
  diffHref: (p: Paper, alert: DedupAlert) => string;
  onStartRename: (p: Paper) => void;
  onCancelRename: () => void;
  onConfirmRename: (p: Paper) => void;
  onRowActions: (p: Paper, action: "reparse" | "delete") => void;
  onCancelJob: (jobId: string) => void;
}

export default function PaperRow(p: PaperRowProps) {
  const localJob = p.paperJob[p.p.id] ? p.jobs[p.paperJob[p.p.id]] : undefined;
  // 列表载荷兜底（15a）：本地任务表只在内存里，离开页面/刷新后为空——未解析论文
  // 用服务端最近一次解析任务显示进度与失败原因；已解析论文不再需要它
  const job = localJob ?? (p.p.parsed ? undefined : p.p.last_job);
  const active = !!job && !["done", "error", "cancelled"].includes(job.status);
  const alerts = p.p.dedup_alerts ?? (p.p.dedup_alert ? [p.p.dedup_alert] : []);
  const renaming = p.renameId === p.p.id;
  return (
    <Fragment key={p.p.id}>
      {alerts.map((a) => (
        <div key={a.id} className="alert lib-alert">
          <Alert size={15} />
          <div className="lib-alert-main">
            <div>
              <b>{a.direction === "new" ? "疑似同族版本：" : "库中新上传了同族版本："}</b>
              《{a.other_title}》{a.other_version ? `（${a.other_version}）` : ""}
              ，综合相似度 <b>{Math.round(a.score * 100)}%</b>。{a.reason}
            </div>
            <div className="score-chips">
              {Object.entries(a.breakdown)
                .filter(([k, v]) => typeof v === "number" && BREAKDOWN_LABELS[k])
                .map(([k, v]) => (
                  <span key={k} className="chip score-chip">
                    {BREAKDOWN_LABELS[k]} {Number(v).toFixed(2)}
                  </span>
                ))}
              {a.breakdown.same_arxiv_id ? <span className="chip score-chip">arXiv 同源</span> : null}
              <a className="chip score-chip link" href={p.diffHref(p.p, a)}>查看差异 →</a>
            </div>
            <div className="decision-row">
              <button className="mini-btn" disabled={p.busyId === p.p.id}
                onClick={() => p.onDecide(p.p, a, "cover")}>覆盖（启用新版）</button>
              <button className="mini-btn" disabled={p.busyId === p.p.id}
                onClick={() => p.onDecide(p.p, a, "keep")}>保留库中版本</button>
              <button className="mini-btn" disabled={p.busyId === p.p.id}
                onClick={() => p.onDecide(p.p, a, "coexist")}>并存</button>
            </div>
          </div>
        </div>
      ))}
      <div className="row-item lib-paper">
        <div className="row-main">
          {renaming ? (
            <div className="lib-rename">
              <input
                className="input input-sm lib-rename-input"
                value={p.renameText}
                autoFocus
                aria-label="修改标题"
                onChange={(e) => p.setRenameText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void p.onConfirmRename(p.p);
                  if (e.key === "Escape") p.onCancelRename();
                }}
                onBlur={p.onCancelRename}
              />
              <button className="mini-btn" onMouseDown={(e) => e.preventDefault()}
                onClick={() => void p.onConfirmRename(p.p)}>保存</button>
              <button className="mini-btn" onMouseDown={(e) => e.preventDefault()}
                onClick={p.onCancelRename}>取消</button>
            </div>
          ) : (
            <>
              <div className="row-title">{p.p.title || "(解析中…)"}</div>
              <div className="row-meta">
                {/* 双模式：arXiv/版本取代语义仅学术文献渲染 */}
                {!p.isGeneral && p.p.arxiv_id ? `arXiv:${p.p.arxiv_id} · ` : ""}
                {p.p.page_count ? `${p.p.page_count} 页 · ` : ""}
                {!p.isGeneral && p.p.supersedes ? "取代库中旧版 · " : ""}
                {!p.isGeneral && p.p.superseded_by ? "已被新版取代 · " : ""}
                id {p.p.id}
              </div>
            </>
          )}
          {active && job && (
            <div className="progress lib-progress">
              <div style={{ width: `${Math.round((job.progress || 0) * 100)}%` }} />
            </div>
          )}
        </div>
        <div className="row-actions">
          {p.p.parsed ? (
            <>
              {/* 站内导航用 next/link（原 <a href> 整页重载，丢失 SPA 状态） */}
              <Link className="mini-btn" href={`/reader/${p.p.id}`}>阅读</Link>
              <Link className="mini-btn" href={`/chat?paper=${p.p.id}`}>问答</Link>
            </>
          ) : job?.status === "error" ? (
            /* 终态失败也要可见（本地或服务端）：此前失败落进「解析中…」兜底分支 */
            <span className="chip" title={job.message}>失败：{job.message}</span>
          ) : job?.status === "cancelled" ? (
            <span className="chip">已取消（可点「重新解析」）</span>
          ) : active && job ? (
            <span className="chip">
              {`${job.message || job.status} ${Math.round((job.progress || 0) * 100)}%`}
            </span>
          ) : (
            /* 无任何任务记录（旧数据/记录被清）：如实说未解析，不再冒充「解析中…」 */
            <span className="chip">未解析（可点「重新解析」）</span>
          )}
          {active && job && (
            <button className="mini-btn" disabled={p.busyId === p.p.id}
              onClick={async () => { await p.onCancelJob(job.id); }}>
              取消
            </button>
          )}
          <button className="mini-btn" disabled={p.busyId === p.p.id}
            onClick={() => p.onStartRename(p.p)}>重命名</button>
          <button className="mini-btn" disabled={p.busyId === p.p.id}
            onClick={() => p.onRowActions(p.p, "reparse")}>重新解析</button>
          <ConfirmDialog danger
            title="彻底删除这篇文献？"
            desc={`《${p.p.title || p.p.id}》的文件与全部索引将被清理，不可恢复。`}
            confirmLabel="彻底删除"
            onConfirm={() => { void p.onRowActions(p.p, "delete"); }}>
            <button className="mini-btn danger" disabled={p.busyId === p.p.id}>删除</button>
          </ConfirmDialog>
        </div>
      </div>
    </Fragment>
  );
}

/** 版本族头部右侧的计数芯片（两种收纳态共用）。 */
export function famChips(group: FamilyGroup) {
  return (
    <div className="row-actions">
      <span className="chip num">{group.versions.length} 个版本</span>
      {group.canonical_version &&
        <span className="chip score-chip">最新 {group.canonical_version}</span>}
      {group.pending_alerts > 0 && (
        <span className="chip score-chip">{group.pending_alerts} 条待决策</span>
      )}
    </div>
  );
}

/** 版本族头部左侧元信息（arXiv / 页数）。 */
export function famMeta(rows: Paper[]) {
  return rows[0] ? (
    <>
      {rows[0].arxiv_id ? `arXiv:${rows[0].arxiv_id} · ` : ""}
      {rows[0].page_count ? `${rows[0].page_count} 页` : "解析中"}
    </>
  ) : null;
}
