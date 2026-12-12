"use client";

/** 文献库域逻辑（R14 自 app/library/page.tsx 逐字迁出，模块一 P0）：
 *  双模式列表/族视图（L8 ≥2 成员成组）/ 上传队列（XHR 进度 + 逐文件独立）/
 *  job 轮询（1s，终态失效缓存）/ 去重三态决策 / 行内重命名 / 重解析/删除/恢复。 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  API, DedupAlert, FamilyGroup, Job, Paper,
  cancelJob, dedupDecision, deletePaper, fetchFamilies, invalidateApiCache, listPapers,
  renamePaper, reparsePaper, restorePaper, uploadPaperWithProgress,
} from "@/lib/api";
import { useIsland } from "@/lib/island";

type Phase = "uploading" | "parsing" | "done" | "reused" | "error";

export interface QueueItem {
  key: string;
  name: string;
  frac: number;        // 上传字节进度 0~1
  phase: Phase;
  message: string;
  paperId?: string;
  jobId?: string;
}

export function useLibrary(docType: "paper" | "general", isGeneral: boolean) {
  const [papers, setPapers] = useState<Paper[]>([]);
  const [archived, setArchived] = useState<Paper[]>([]);
  const [jobs, setJobs] = useState<Record<string, Job>>({});        // jobId -> Job
  const [paperJob, setPaperJob] = useState<Record<string, string>>({}); // paperId -> jobId
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [notice, setNotice] = useState("");
  const [dragging, setDragging] = useState(false);
  const [busyId, setBusyId] = useState("");
  const [families, setFamilies] = useState<FamilyGroup[]>([]);
  const [collapsedFams, setCollapsedFams] = useState<Record<string, boolean>>({});
  // 列表拉取失败要显式暴露：此前失败被当成「暂无论文」空态（后端未起 ≠ 库为空），
  // 且挂载 effect 不接 catch，整条 Promise 变成未处理 rejection
  const [listFailed, setListFailed] = useState(false);
  const [listRetryTick, setListRetryTick] = useState(0);
  // 行内重命名（v4：替换 window.prompt 的最小编辑态）
  const [renameId, setRenameId] = useState("");
  const [renameText, setRenameText] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const island = useIsland();

  const refresh = useCallback(async () => {
    // 双模式：本页只展示当前模式的文档；族视图仅专业模式拉取（普通文档无版本族）
    try {
      const [active, all, fams] = await Promise.all([
        listPapers(false, docType), listPapers(true, docType),
        isGeneral ? Promise.resolve([]) : fetchFamilies().catch(() => []),
      ]);
      setPapers(active);
      setArchived(all.filter((p) => p.status === "archived"));
      setFamilies(fams);
      setListFailed(false);
      // 15a/刷新续追踪：把列表载荷的最近解析任务并入本地任务表。jobs 只在内存里，
      // 离开页面再回来（或刷新）后为空——未解析论文的进度条/取消按钮/失败原因全都
      // 无处安放，且「无 job 就不轮询」会让解析完成后也停在「解析中…」。
      // 只补 !parsed 的行（已解析的终态任务不进轮询）；本地已有的记录（本会话更熟，
      // 含查询失败占位）优先，不覆盖。
      const seeding: Record<string, Job> = {};
      const pjob: Record<string, string> = {};
      for (const p of [...active, ...all]) {
        if (p.parsed || !p.last_job) continue;
        seeding[p.last_job.id] = p.last_job;
        pjob[p.id] = p.last_job.id;
      }
      if (Object.keys(seeding).length) {
        setJobs((prev) => ({ ...seeding, ...prev }));
        setPaperJob((prev) => ({ ...pjob, ...prev }));
      }
    } catch {
      // 不抛给调用方：写操作路径（decide/rowActions 等）await refresh 后自有一套提示，
      // 这里失败统一落到列表失败横幅（页面据此渲染「端点不可用 + 重试」而非空态）
      setListFailed(true);
    }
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

  const pollBusyRef = useRef(false);                       // 轮询在途防重叠：interval 重建后上一轮 await 未归不得重入
  const jobFailRef = useRef<Record<string, number>>({});   // 连续查询失败计数（404/断网此前被 r.ok 静默吞掉、永不终态）

  useEffect(() => {
    const timer = setInterval(async () => {
      const running = Object.values(jobs).filter(
        (j) => j.status === "queued" || j.status === "running"
          || j.status === "cancel_requested"
      );
      if (!running.length || pollBusyRef.current) return;
      pollBusyRef.current = true;
      try {
        for (const j of running) {
          try {
            const r = await fetch(`${API}/api/jobs/${j.id}`, { cache: "no-store" });
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            jobFailRef.current[j.id] = 0;
            const fresh: Job = await r.json();
            setJobs((prev) => ({ ...prev, [j.id]: fresh }));
            if (["done", "error", "cancelled"].includes(fresh.status)) {
              delete jobFailRef.current[j.id];
              invalidateApiCache("api/papers");   // 解析终态 → 强制下次列表拉新（服务端也已 bump revision）
              refresh();
              setQueue((prev) => prev.map((q) => q.jobId === j.id && q.phase === "parsing"
                ? { ...q, phase: fresh.status === "done" ? "done" : fresh.status === "error"
                  ? "error" : "done",
                  message: fresh.status === "done" ? "解析完成" : fresh.message }
                : q));
            }
          } catch (e) {
            // 连续 N 次失败（404=任务已丢失 / 网关 5xx / 断网）→ 标记该任务失败并给出可见信息，
            // 不再每秒空转。8 次 ≈ 8 秒，远大于正常查询抖动。
            const n = (jobFailRef.current[j.id] ?? 0) + 1;
            jobFailRef.current[j.id] = n;
            if (n >= 8) {
              delete jobFailRef.current[j.id];
              const msg = `任务查询连续失败（${e instanceof Error ? e.message : e}），已停止追踪该任务`;
              setJobs((prev) => ({ ...prev, [j.id]: { id: j.id, status: "error", progress: 0, message: msg } }));
              setQueue((prev) => prev.map((q) => q.jobId === j.id && q.phase === "parsing"
                ? { ...q, phase: "error", message: msg } : q));
              island.emit({ key: "job", kind: "error", title: "解析任务失去响应", detail: msg });
            }
          }
        }
      } finally {
        pollBusyRef.current = false;
      }
    }, 1000);
    return () => clearInterval(timer);
  }, [jobs, refresh]);

  // retryTick 只由失败横幅的「重试」钮触发：重跑 refresh 清 listFailed（成功时）
  useEffect(() => { void refresh(); }, [refresh, listRetryTick]);

  const upload = async (files: File[]) => {
    island.emit({ key: "upload", kind: "progress", title: `上传 ${files.length} 个文件…`,
      indeterminate: true });
    const items: QueueItem[] = files.map((f, i) => ({
      key: `${Date.now()}_${i}_${f.name}`, name: f.name, frac: 0,
      phase: "uploading", message: "上传中 0%",
    }));
    setQueue((prev) => [...items, ...prev].slice(0, 12));
    setNotice("");
    let failed = 0;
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
        failed += 1;
        setQueue((prev) => prev.map((q) => q.key === key
          ? { ...q, phase: "error", message: e instanceof Error ? e.message : String(e) } : q));
        island.emit({ key: "upload", kind: "error", title: `《${files[i].name}》上传失败`,
          detail: e instanceof Error ? e.message : String(e) });
      }
    }
    // 全部失败不再报绿色成功：0 失败才报成功，否则给错误汇总
    if (failed === 0) {
      island.emit({ key: "upload", kind: "success",
        title: `上传完成(${files.length} 个文件)`, detail: "解析在后台进行,进度见队列" });
    } else {
      island.emit({ key: "upload", kind: "error",
        title: `上传完成：${failed}/${files.length} 个文件失败`, detail: "失败原因见队列与上方提示" });
    }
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

  const restore = async (p: Paper) => {
    setBusyId(p.id);
    try { await restorePaper(p.id); await refresh(); }
    catch (e) { setNotice(e instanceof Error ? e.message : String(e)); }   // 与 decide 同一错误提示口径
    finally { setBusyId(""); }
  };

  const removeArchived = async (p: Paper) => {
    setBusyId(p.id);
    try { await deletePaper(p.id); await refresh(); }
    catch (e) { setNotice(e instanceof Error ? e.message : String(e)); }
    finally { setBusyId(""); }
  };

  return {
    papers, archived, families, grouped, jobs, paperJob, queue, notice,
    dragging, setDragging, busyId, collapsedFams, setCollapsedFams,
    renameId, renameText, setRenameText, fileRef,
    upload, onDrop, decide, diffHref,
    startRename, cancelRename, confirmRename, rowActions, restore, removeArchived,
    listFailed, retryList: () => setListRetryTick((n) => n + 1),
  };
}
