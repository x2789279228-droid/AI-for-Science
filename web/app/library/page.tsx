"use client";

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  API, DedupAlert, FamilyGroup, Job, Paper,
  cancelJob, dedupDecision, deletePaper, fetchFamilies, invalidateApiCache, listPapers,
  renamePaper, reparsePaper, restorePaper, uploadPaperWithProgress,
} from "@/lib/api";
import { useIsland } from "@/lib/island";
import { useShell } from "@/components/ShellContext";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import { Alert, ChevronDown, ChevronRight, Refresh, Upload } from "@/components/icons";

type Phase = "uploading" | "parsing" | "done" | "reused" | "error";

interface QueueItem {
  key: string;
  name: string;
  frac: number;        // 上传字节进度 0~1
  phase: Phase;
  message: string;
  paperId?: string;
  jobId?: string;
}

const BREAKDOWN_LABELS: Record<string, string> = {
  title: "标题", vector: "摘要向量", author: "作者", minhash: "正文指纹",
  rerank: "精排", llm: "LLM复核", containment: "包含度", ngram: "字符n-gram", year: "年份",
};

export default function LibraryPage() {
  const [papers, setPapers] = useState<Paper[]>([]);
  const [archived, setArchived] = useState<Paper[]>([]);
  const [jobs, setJobs] = useState<Record<string, Job>>({});        // jobId -> Job
  const [paperJob, setPaperJob] = useState<Record<string, string>>({}); // paperId -> jobId
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [notice, setNotice] = useState("");
  const [dragging, setDragging] = useState(false);
  const [busyId, setBusyId] = useState("");
  const [showArchived, setShowArchived] = useState(false);
  const [families, setFamilies] = useState<FamilyGroup[]>([]);
  const [collapsedFams, setCollapsedFams] = useState<Record<string, boolean>>({});
  // 行内重命名（v4：替换 window.prompt 的最小编辑态）
  const [renameId, setRenameId] = useState("");
  const [renameText, setRenameText] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const island = useIsland();
  const { docMode } = useShell();
  const isGeneral = docMode === "general";
  const docType = isGeneral ? "general" as const : "paper" as const;

  const refresh = useCallback(async () => {
    // 双模式：本页只展示当前模式的文档；族视图仅专业模式拉取（普通文档无版本族）
    const [active, all, fams] = await Promise.all([
      listPapers(false, docType), listPapers(true, docType),
      isGeneral ? Promise.resolve([]) : fetchFamilies().catch(() => []),
    ]);
    setPapers(active);
    setArchived(all.filter((p) => p.status === "archived"));
    setFamilies(fams);
  }, [docType, isGeneral]);

  // 族分组（L8 族视图）：≥2 成员的族成组渲染，散篇保持平铺
  const grouped = useMemo(() => {
    const map: Record<string, FamilyGroup> = {};
    for (const f of families) for (const v of f.versions) map[v.id] = f;
    const groups: { group: FamilyGroup; rows: Paper[] }[] = [];
    const singles: Paper[] = [];
    const seen = new Set<string>();
    for (const p of papers) {
      const f = map[p.id];
      if (f && f.versions.length >= 2) {
        if (seen.has(f.family_id)) continue;
        seen.add(f.family_id);
        const ids = new Set(f.versions.map((v) => v.id));
        groups.push({ group: f, rows: papers.filter((x) => ids.has(x.id)) });
      } else {
        singles.push(p);
      }
    }
    return { groups, singles };
  }, [papers, families]);

  useEffect(() => {
    const timer = setInterval(async () => {
      const running = Object.values(jobs).filter(
        (j) => j.status === "queued" || j.status === "running"
          || j.status === "cancel_requested"
      );
      if (!running.length) return;
      for (const j of running) {
        const r = await fetch(`${API}/api/jobs/${j.id}`, { cache: "no-store" });
        if (r.ok) {
          const fresh: Job = await r.json();
          setJobs((prev) => ({ ...prev, [j.id]: fresh }));
          if (["done", "error", "cancelled"].includes(fresh.status)) {
            invalidateApiCache("api/papers");   // 解析终态 → 强制下次列表拉新（服务端也已 bump revision）
            refresh();
            setQueue((prev) => prev.map((q) => q.jobId === j.id && q.phase === "parsing"
              ? { ...q, phase: fresh.status === "done" ? "done" : fresh.status === "error"
                ? "error" : "done",
                message: fresh.status === "done" ? "解析完成" : fresh.message }
              : q));
          }
        }
      }
    }, 1000);
    return () => clearInterval(timer);
  }, [jobs, refresh]);

  useEffect(() => { refresh(); }, [refresh]);

  const upload = async (files: File[]) => {
    island.emit({ key: "upload", kind: "progress", title: `上传 ${files.length} 个文件…`,
      indeterminate: true });
    const items: QueueItem[] = files.map((f, i) => ({
      key: `${Date.now()}_${i}_${f.name}`, name: f.name, frac: 0,
      phase: "uploading", message: "上传中 0%",
    }));
    setQueue((prev) => [...items, ...prev].slice(0, 12));
    setNotice("");
    for (let i = 0; i < files.length; i++) {
      const key = items[i].key;
      try {
        // 逐文件独立处理：单个失败不影响其他（批量 P0 硬要求）；归属当前模式
        const data = await uploadPaperWithProgress(files[i], (frac) => {
          setQueue((prev) => prev.map((q) => q.key === key
            ? { ...q, frac, message: `上传中 ${Math.round(frac * 100)}%` } : q));
          island.emit({ key: "upload", kind: "progress", title: `上传《${files[i].name}》`,
            progress: frac });
        }, docType);
        if (data.dedup === "exact_file") {
          setQueue((prev) => prev.map((q) => q.key === key
            ? { ...q, phase: "reused", message: `与《${data.existing_title}》文件相同，已复用` } : q));
        } else if (data.job_id) {
          setJobs((prev) => ({ ...prev, [data.job_id!]: {
            id: data.job_id!, status: "queued", progress: 0, message: "排队中" } }));
          setPaperJob((prev) => ({ ...prev, [data.paper_id!]: data.job_id! }));
          setQueue((prev) => prev.map((q) => q.key === key
            ? { ...q, phase: "parsing", frac: 1, paperId: data.paper_id, jobId: data.job_id!,
              message: "排队解析…" } : q));
          island.emit({ key: "upload", kind: "progress", title: "已入库 · 排队解析",
            detail: files[i].name, indeterminate: true });
        } else {
          setQueue((prev) => prev.map((q) => q.key === key
            ? { ...q, phase: "done", message: "完成" } : q));
        }
      } catch (e) {
        setQueue((prev) => prev.map((q) => q.key === key
          ? { ...q, phase: "error", message: e instanceof Error ? e.message : String(e) } : q));
        island.emit({ key: "upload", kind: "error", title: `《${files[i].name}》上传失败`,
          detail: e instanceof Error ? e.message : String(e) });
      }
    }
    island.emit({ key: "upload", kind: "success",
      title: `上传完成(${files.length} 个文件)`, detail: "解析在后台进行,进度见队列" });
    await refresh();
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const files = Array.from(e.dataTransfer.files).filter(
      (f) => f.name.toLowerCase().endsWith(".pdf"));
    if (files.length) upload(files);
  };

  const decide = async (p: Paper, alert: DedupAlert, decision: "cover" | "keep" | "coexist") => {
    setBusyId(p.id);
    try {
      await dedupDecision(p.id, decision, alert.other_paper_id);
      const label = decision === "cover" ? "覆盖（旧版已归档）" : decision === "keep"
        ? "保留库中版本（新上传已归档）" : "两版本并存";
      setNotice(`已${label}：《${alert.other_title}》`);
      island.emit({ key: "dedup", kind: "success", title: `版本决策：${label}`,
        detail: alert.other_title });
      await refresh();
    } catch (e) {
      setNotice(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId("");
    }
  };

  const diffHref = (p: Paper, alert: DedupAlert) =>
    alert.direction === "new"
      ? `/diff/${p.id}?base=${alert.other_paper_id}`
      : `/diff/${alert.other_paper_id}?base=${p.id}`;

  const startRename = (p: Paper) => {
    setRenameId(p.id);
    setRenameText(p.title || "");
  };

  const cancelRename = () => {
    setRenameId("");
    setRenameText("");
  };

  const confirmRename = async (p: Paper) => {
    const title = renameText.trim();
    cancelRename();
    if (!title) return;
    setBusyId(p.id);
    try {
      await renamePaper(p.id, title);
      await refresh();
    } catch (e) {
      setNotice(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId("");
    }
  };

  const rowActions = async (p: Paper, action: "reparse" | "delete") => {
    setBusyId(p.id);
    try {
      if (action === "reparse") {
        const r = await reparsePaper(p.id);
        setJobs((prev) => ({ ...prev, [r.job_id]: {
          id: r.job_id, status: "queued", progress: 0, message: "重新排队解析" } }));
        setPaperJob((prev) => ({ ...prev, [p.id]: r.job_id }));
      } else {   // delete：已由 ConfirmDialog 确认，不再二次弹原生框
        await deletePaper(p.id);
        await refresh();
      }
    } catch (e) {
      setNotice(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId("");
    }
  };

  const paperRow = (p: Paper) => {
    const jobId = paperJob[p.id];
    const job = jobId ? jobs[jobId] : undefined;
    const active = job && !["done", "error", "cancelled"].includes(job.status);
    const alerts = p.dedup_alerts ?? (p.dedup_alert ? [p.dedup_alert] : []);
    const renaming = renameId === p.id;
    return (
      <Fragment key={p.id}>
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
                <a className="chip score-chip link" href={diffHref(p, a)}>查看差异 →</a>
              </div>
              <div className="decision-row">
                <button className="mini-btn" disabled={busyId === p.id}
                  onClick={() => decide(p, a, "cover")}>覆盖（启用新版）</button>
                <button className="mini-btn" disabled={busyId === p.id}
                  onClick={() => decide(p, a, "keep")}>保留库中版本</button>
                <button className="mini-btn" disabled={busyId === p.id}
                  onClick={() => decide(p, a, "coexist")}>并存</button>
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
                  value={renameText}
                  autoFocus
                  aria-label="修改标题"
                  onChange={(e) => setRenameText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void confirmRename(p);
                    if (e.key === "Escape") cancelRename();
                  }}
                  onBlur={cancelRename}
                />
                <button className="mini-btn" onMouseDown={(e) => e.preventDefault()}
                  onClick={() => void confirmRename(p)}>保存</button>
                <button className="mini-btn" onMouseDown={(e) => e.preventDefault()}
                  onClick={cancelRename}>取消</button>
              </div>
            ) : (
              <>
                <div className="row-title">{p.title || "(解析中…)"}</div>
                <div className="row-meta">
                  {/* 双模式：arXiv/版本取代语义仅学术文献渲染 */}
                  {!isGeneral && p.arxiv_id ? `arXiv:${p.arxiv_id} · ` : ""}
                  {p.page_count ? `${p.page_count} 页 · ` : ""}
                  {!isGeneral && p.supersedes ? "取代库中旧版 · " : ""}
                  {!isGeneral && p.superseded_by ? "已被新版取代 · " : ""}
                  id {p.id}
                </div>
              </>
            )}
            {active && job && (
              <div className="progress lib-progress">
                <div style={{ width: `${Math.round(job.progress * 100)}%` }} />
              </div>
            )}
          </div>
          <div className="row-actions">
            {p.parsed ? (
              <>
                <a className="mini-btn" href={`/reader/${p.id}`}>阅读</a>
                <a className="mini-btn" href={`/chat?paper=${p.id}`}>问答</a>
              </>
            ) : active ? (
              <span className="chip">
                {job!.status === "error" ? `失败：${job!.message}`
                  : `${job!.message || job!.status} ${Math.round(job!.progress * 100)}%`}
              </span>
            ) : (
              <span className="chip">解析中…</span>
            )}
            {active && job && (
              <button className="mini-btn" disabled={busyId === p.id}
                onClick={async () => { await cancelJob(job.id); }}>
                取消
              </button>
            )}
            <button className="mini-btn" disabled={busyId === p.id}
              onClick={() => startRename(p)}>重命名</button>
            <button className="mini-btn" disabled={busyId === p.id}
              onClick={() => rowActions(p, "reparse")}>重新解析</button>
            <ConfirmDialog danger
              title="彻底删除这篇文献？"
              desc={`《${p.title || p.id}》的文件与全部索引将被清理，不可恢复。`}
              confirmLabel="彻底删除"
              onConfirm={() => { void rowActions(p, "delete"); }}>
              <button className="mini-btn danger" disabled={busyId === p.id}>删除</button>
            </ConfirmDialog>
          </div>
        </div>
      </Fragment>
    );
  };

  // 版本族头部右侧的计数芯片（两种收纳态共用）
  const famChips = (group: FamilyGroup) => (
    <div className="row-actions">
      <span className="chip num">{group.versions.length} 个版本</span>
      {group.canonical_version &&
        <span className="chip score-chip">最新 {group.canonical_version}</span>}
      {group.pending_alerts > 0 && (
        <span className="chip score-chip">{group.pending_alerts} 条待决策</span>
      )}
    </div>
  );

  // 版本族头部左侧元信息（arXiv / 页数）
  const famMeta = (rows: Paper[]) => rows[0] ? (
    <>
      {rows[0].arxiv_id ? `arXiv:${rows[0].arxiv_id} · ` : ""}
      {rows[0].page_count ? `${rows[0].page_count} 页` : "解析中"}
    </>
  ) : null;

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
            className={`lib-drop${dragging ? " drag" : ""}`}
            onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
            onClick={() => fileRef.current?.click()}
          >
            <Upload size={22} />
            <div><b>拖拽 PDF 到此处</b>，或点击选择文件（支持批量）</div>
            <small className="muted">
              {isGeneral
                ? "教材 / 讲义 / 报告 / 手册 / 合同等任意 PDF；矢量 PDF / 扫描件 / 超长文档均可，同名同文件自动去重"
                : "矢量 PDF / 扫描件 / 超长文档；同名同文件自动去重，语义同族上传后预警"}
            </small>
            <input ref={fileRef} type="file" accept="application/pdf" multiple
              onChange={(e) => e.target.files && upload(Array.from(e.target.files))}
              className="lib-file-input" />
          </div>
          {queue.length > 0 && (
            <div className="queue-list">
              {queue.map((q) => (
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
                    {q.phase === "parsing" && q.jobId && jobs[q.jobId] && (
                      <div className="progress">
                        <div style={{ width: `${Math.round((jobs[q.jobId].progress || 0) * 100)}%` }} />
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
          {notice && (
            <div className="alert lib-notice">
              <Alert size={15} />{notice}
            </div>
          )}
        </div>

        <div className="card card-in" style={{ ["--i" as string]: 1 }}>
          <h2>已入库（{papers.length}）</h2>
          {papers.length === 0 && (
            <p className="kv">{isGeneral ? "暂无文档，先上传一份 PDF。" : "暂无论文，先上传一份 PDF。"}</p>
          )}
          {grouped.groups.map(({ group, rows }) => {
            const collapsed = !!collapsedFams[group.family_id];
            const expand = () =>
              setCollapsedFams((m) => ({ ...m, [group.family_id]: false }));
            const collapse = () =>
              setCollapsedFams((m) => ({ ...m, [group.family_id]: true }));
            return (
              <div key={group.family_id} className="lib-fam">
                {collapsed ? (
                  /* 收纳态（v4 平面化）：一行摘要 + 计数芯片，点击展开完整列表 */
                  <div className="row-item lib-fam-head" title="展开列表" onClick={expand}>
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
                  </div>
                ) : (
                  <>
                    <div className="row-item lib-fam-head" title="收起为书堆" onClick={collapse}>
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
                    </div>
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
                    {rows.map(paperRow)}
                  </>
                )}
              </div>
            );
          })}
          {grouped.singles.map(paperRow)}
        </div>

        {archived.length > 0 && (
          <div className={`card acc lib-acc${showArchived ? " open" : ""} card-in`}
            style={{ ["--i" as string]: 2 }}>
            <h2 className="acc-trigger lib-acc-trigger"
              onClick={() => setShowArchived((v) => !v)}>
              已归档（{archived.length}）<ChevronRight size={14} className="lib-caret" />
            </h2>
            <div className="acc-body"><div className="acc-inner">
              <p className="kv muted">
                被覆盖/被保留决策归档的版本；不参与检索与问答，可恢复或彻底删除。
              </p>
              {archived.map((p) => (
                <div className="row-item" key={p.id}>
                  <div className="row-main">
                    <div className="row-title">{p.title}</div>
                    <div className="row-meta">
                      {p.superseded_by ? `被 ${p.superseded_by} 取代 · ` : ""}
                      {p.page_count ? `${p.page_count} 页 · ` : ""}id {p.id}
                    </div>
                  </div>
                  <div className="row-actions">
                    <button className="mini-btn" disabled={busyId === p.id}
                      onClick={async () => {
                        setBusyId(p.id);
                        try { await restorePaper(p.id); await refresh(); }
                        finally { setBusyId(""); }
                      }}>恢复</button>
                    <ConfirmDialog danger
                      title="彻底删除这篇归档文献？"
                      desc={`《${p.title}》不可恢复。`}
                      confirmLabel="彻底删除"
                      onConfirm={async () => {
                        setBusyId(p.id);
                        try { await deletePaper(p.id); await refresh(); }
                        finally { setBusyId(""); }
                      }}>
                      <button className="mini-btn danger" disabled={busyId === p.id}>彻底删除</button>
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
