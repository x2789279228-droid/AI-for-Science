"use client";

/**
 * 文献库（模块一 P0）：上传解析 / 同族预警三态决策 / 版本族视图 / 归档恢复。
 * R14 功能化：域逻辑外迁 features/library/useLibrary（上传队列/job 轮询/
 * 决策/重命名/删除恢复），行视图迁 components/library/PaperRow；
 * 本页保留上传卡、族分组收纳与归档手风琴的组合（行为逐字保留）。
 */
import { useState } from "react";
import { cancelJob } from "@/lib/api";
import { useShell } from "@/components/ShellContext";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import { Alert, AlertCircle, ChevronDown, ChevronRight, Refresh, Upload } from "@/components/icons";
import PaperRow, { famChips, famMeta } from "@/components/library/PaperRow";
import { useLibrary } from "@/features/library/useLibrary";

export default function LibraryPage() {
  const [showArchived, setShowArchived] = useState(false);
  const { docMode } = useShell();
  const isGeneral = docMode === "general";
  const docType = isGeneral ? "general" as const : "paper" as const;
  const lib = useLibrary(docType, isGeneral);
  // 取消失败走控制台留痕（页面无 toast/状态通道；避免 void promise 变成未处理 rejection）
  const cancelJobSafe = (jobId: string) =>
    cancelJob(jobId).catch((e) => console.error(`取消解析任务失败（${jobId}）：`, e));

  return (
    <div className="page">
      <div className="page-inner">
        <div className="page-head">
          <div className="page-head-main">
            <h1>{isGeneral ? "文档库" : "文献库"}</h1>
            <span className="page-sub">
              {isGeneral ? "上传解析 · 文档溯源问答" : "上传解析 · 同族预警 · 版本管理"}
            </span>
          </div>
        </div>

        <div className="card card-in" style={{ ["--i" as string]: 0 }}>
          <h2>{isGeneral ? "上传文档 PDF" : "上传论文 PDF"}</h2>
          <div
            className={`lib-drop${lib.dragging ? " drag" : ""}`}
            role="button" tabIndex={0}
            aria-label="上传 PDF：拖拽文件到此处，或按 Enter 选择文件（支持批量）"
            onDragOver={(e) => { e.preventDefault(); lib.setDragging(true); }}
            onDragLeave={() => lib.setDragging(false)}
            onDrop={lib.onDrop}
            onClick={(e) => {
              // 点击落在原生 input 上时不再转触发（否则双重唤起文件选择器）
              if ((e.target as HTMLElement).tagName !== "INPUT") lib.fileRef.current?.click();
            }}
            onKeyDown={(e) => {
              if (e.key !== "Enter" && e.key !== " ") return;
              e.preventDefault();
              lib.fileRef.current?.click();
            }}
          >
            <Upload size={22} />
            <div><b>拖拽 PDF 到此处</b>，或点击选择文件（支持批量）</div>
            <small className="muted">
              {isGeneral
                ? "教材 / 讲义 / 报告 / 手册 / 合同等任意 PDF；矢量 PDF / 扫描件 / 超长文档均可，同名同文件自动去重"
                : "矢量 PDF / 扫描件 / 超长文档；同名同文件自动去重，语义同族上传后预警"}
            </small>
            {/* 原生文件输入只保留程序触发（原 display:none 让键盘用户无法上传）：焦点停在
                外层 dropzone 这一个 Tab 停靠点上，Enter/Space 唤起选择器——输入自身若也可聚焦，
                同一操作会出现两个连续的 Tab 停靠点 */}
            <input ref={lib.fileRef} type="file" accept="application/pdf" multiple
              tabIndex={-1} aria-hidden="true"
              onChange={(e) => e.target.files && lib.upload(Array.from(e.target.files))}
              className="sr-only" />
          </div>
          {lib.queue.length > 0 && (
            <div className="queue-list">
              {lib.queue.map((q) => (
                <div key={q.key} className={`row-item queue-item ${q.phase}`}>
                  <div className="row-main">
                    <span className="row-title queue-name">{q.name}</span>
                    <span className="row-meta queue-msg">
                      {q.phase === "error" ? `失败：${q.message}` : q.message}
                    </span>
                    {q.phase === "uploading" && (
                      <div className="progress">
                        <div style={{ width: `${Math.round(q.frac * 100)}%` }} />
                      </div>
                    )}
                    {q.phase === "parsing" && q.jobId && lib.jobs[q.jobId] && (
                      <div className="progress">
                        <div style={{ width: `${Math.round((lib.jobs[q.jobId].progress || 0) * 100)}%` }} />
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
          {lib.notice && (
            <div className="alert lib-notice">
              <Alert size={15} />{lib.notice}
            </div>
          )}
        </div>

        {/* 列表拉取失败 ≠ 空库：显式报错 + 重试（此前失败被当成「暂无论文」并静默抛未处理 rejection） */}
        {lib.listFailed && (
          <div className="lib-error" data-testid="library-list-error">
            <AlertCircle size={14} />
            文献列表不可用——请确认 API 已启动后
            <button type="button" className="mini-btn" onClick={lib.retryList}>重试</button>
          </div>
        )}

        <div className="card card-in" style={{ ["--i" as string]: 1 }}>
          <h2>已入库（{lib.papers.length}）</h2>
          {!lib.listFailed && lib.papers.length === 0 && (
            <p className="kv">{isGeneral ? "暂无文档，先上传一份 PDF。" : "暂无论文，先上传一份 PDF。"}</p>
          )}
          {lib.grouped.groups.map(({ group, rows }) => {
            const collapsed = !!lib.collapsedFams[group.family_id];
            const expand = () =>
              lib.setCollapsedFams((m) => ({ ...m, [group.family_id]: false }));
            const collapse = () =>
              lib.setCollapsedFams((m) => ({ ...m, [group.family_id]: true }));
            return (
              <div key={group.family_id} className="lib-fam">
                {collapsed ? (
                  /* 收纳态（v4 平面化）：一行摘要 + 计数芯片，点击展开完整列表（真 <button>，键盘可达） */
                  <button type="button" className="row-item lib-fam-head" title="展开列表"
                    aria-expanded={false} onClick={expand}>
                    <div className="row-main">
                      <div className="row-title">{group.canonical_title}</div>
                      <div className="row-meta lib-meta-row">
                        {famMeta(rows)}
                        {rows[0] ? <span className="lib-meta-sep"> · </span> : null}
                        <Refresh size={12} />
                        <span>翻面看其他 {group.versions.length} 个版本</span>
                      </div>
                    </div>
                    {famChips(group)}
                    <ChevronDown size={16} className="lib-caret" />
                  </button>
                ) : (
                  <>
                    <button type="button" className="row-item lib-fam-head" title="收起为书堆"
                      aria-expanded={true} onClick={collapse}>
                      <div className="row-main">
                        <div className="row-title">{group.canonical_title}</div>
                        <div className="row-meta lib-meta-row">
                          {famMeta(rows)}
                          <span className="lib-meta-sep"> · </span>
                          <span>收起为书堆</span>
                          <ChevronDown size={14} className="lib-caret lib-caret-up" />
                        </div>
                      </div>
                      {famChips(group)}
                    </button>
                    <div className="lib-fam-versions">
                      {group.versions.map((v) => (
                        <span key={v.id}
                          className={`chip lib-ver-chip${v.status === "archived" ? " lib-ver-archived" : ""}`}>
                          {v.status === "archived"
                            ? <s>{v.version || "无版本号"}（已归档）</s>
                            : <a href={`/reader/${v.id}`} title="打开阅读器">{v.version || "无版本号"}</a>}
                          {v.pending_alerts > 0 ? <Alert size={12} className="lib-ver-warn" /> : null}
                        </span>
                      ))}
                    </div>
                    {rows.map((p) => (
                      <PaperRow key={p.id} p={p} isGeneral={isGeneral}
                        jobs={lib.jobs} paperJob={lib.paperJob} busyId={lib.busyId}
                        renameId={lib.renameId} renameText={lib.renameText}
                        setRenameText={lib.setRenameText}
                        onDecide={(pp, a, d) => void lib.decide(pp, a, d)}
                        diffHref={lib.diffHref}
                        onStartRename={lib.startRename}
                        onCancelRename={lib.cancelRename}
                        onConfirmRename={(pp) => void lib.confirmRename(pp)}
                        onRowActions={(pp, a) => void lib.rowActions(pp, a)}
                        onCancelJob={cancelJobSafe}
                      />
                    ))}
                  </>
                )}
              </div>
            );
          })}
          {lib.grouped.singles.map((p) => (
            <PaperRow key={p.id} p={p} isGeneral={isGeneral}
              jobs={lib.jobs} paperJob={lib.paperJob} busyId={lib.busyId}
              renameId={lib.renameId} renameText={lib.renameText}
              setRenameText={lib.setRenameText}
              onDecide={(pp, a, d) => void lib.decide(pp, a, d)}
              diffHref={lib.diffHref}
              onStartRename={lib.startRename}
              onCancelRename={lib.cancelRename}
              onConfirmRename={(pp) => void lib.confirmRename(pp)}
              onRowActions={(pp, a) => void lib.rowActions(pp, a)}
              onCancelJob={cancelJobSafe}
            />
          ))}
        </div>

        {lib.archived.length > 0 && (
          <div className={`card acc lib-acc${showArchived ? " open" : ""} card-in`}
            style={{ ["--i" as string]: 2 }}>
            {/* 触发器内嵌真 <button>（原 onClick 挂在 h2 上，键盘开不了归档；AccCard 同款做法） */}
            <h2 className="acc-trigger lib-acc-trigger">
              <button type="button" className="acc-head-btn" aria-expanded={showArchived}
                onClick={() => setShowArchived((v) => !v)}>
                已归档（{lib.archived.length}）<ChevronRight size={14} className="lib-caret" />
              </button>
            </h2>
            <div className="acc-body"><div className="acc-inner">
              <p className="kv muted">
                被覆盖/被保留决策归档的版本；不参与检索与问答，可恢复或彻底删除。
              </p>
              {lib.archived.map((p) => (
                <div className="row-item" key={p.id}>
                  <div className="row-main">
                    <div className="row-title">{p.title}</div>
                    <div className="row-meta">
                      {p.superseded_by ? `被 ${p.superseded_by} 取代 · ` : ""}
                      {p.page_count ? `${p.page_count} 页 · ` : ""}id {p.id}
                    </div>
                  </div>
                  <div className="row-actions">
                    <button className="mini-btn" disabled={lib.busyId === p.id}
                      onClick={() => void lib.restore(p)}>恢复</button>
                    <ConfirmDialog danger
                      title="彻底删除这篇归档文献？"
                      desc={`《${p.title}》不可恢复。`}
                      confirmLabel="彻底删除"
                      onConfirm={() => { void lib.removeArchived(p); }}>
                      <button className="mini-btn danger" disabled={lib.busyId === p.id}>彻底删除</button>
                    </ConfirmDialog>
                  </div>
                </div>
              ))}
            </div></div>
          </div>
        )}
      </div>
    </div>
  );
}
