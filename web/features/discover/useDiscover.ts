"use client";

/** 检索发现域逻辑（R14 自 app/discover/page.tsx 逐字迁出，模块四）：
 *  ① 多源搜索（streamMultiSearch + auto 闭环 streamDiscover）/ ② 参考文献下钻
 *  （粘贴补全 + 库内导入含金量）/ ③ 追踪订阅（Sickle/Atom）/ ④ 推荐流（画像打分+反馈）。 */
import { useCallback, useEffect, useState } from "react";
import {
  API, ArxivEntry, discoverDownload, fetchRepro, listPapers, multiDownload, ReproRepo,
  recommendApi, Recommendation, streamDiscover, streamMultiSearch,
  trackingApi, TrackingSub, TrackedItem, MultiEntry,
} from "@/lib/api";
import type { Paper } from "@/lib/api";
import { useIsland } from "@/lib/island";

type Phase = "idle" | "searching" | "done" | "error";

export function useDiscover(zone: string) {
  const [papers, setPapers] = useState<Paper[]>([]);
  const island = useIsland();
  useEffect(() => { listPapers().then(setPapers).catch(() => {}); }, []);

  // ---- ① 搜索区（多源） ----
  const [query, setQuery] = useState("");
  const [auto, setAuto] = useState(false);
  const [phase, setPhase] = useState<Phase>("idle");
  const [statusLine, setStatusLine] = useState("");
  const [entries, setEntries] = useState<MultiEntry[]>([]);
  const [source, setSource] = useState("");
  const [picked, setPicked] = useState<string | null>(null);
  const [dlState, setDlState] = useState<{ key: string; msg: string } | null>(null);
  const [finalPaper, setFinalPaper] = useState("");
  const [repros, setRepros] = useState<Record<string, ReproRepo[]>>({});

  const run = (overrideQ?: string) => {
    const qv = (typeof overrideQ === "string" ? overrideQ : query).trim();
    if (!qv || phase === "searching") return;
    setQuery(qv);
    setPhase("searching");
    setEntries([]);
    setStatusLine("多源检索中…");
    island.emit({ key: "search", kind: "progress", title: "多源检索中",
      detail: qv, indeterminate: true });
    streamMultiSearch({ query: qv }, {
      status: (d) => {
        setStatusLine(`[${d.source ?? d.stage}] ${d.note}`);
        island.emit({ key: "search", kind: "progress", title: `多源检索中 · [${d.source ?? d.stage}]`,
          detail: d.note, indeterminate: true });
      },
      results: (d) => {
        setEntries(d.entries as unknown as MultiEntry[]);
        setSource(d.source);
        setStatusLine(`检索完成：${(d.entries ?? []).length} 篇（多源去重后）`);
        setPhase("done");
        island.emit({ key: "search", kind: "success",
          title: `检索完成：${(d.entries ?? []).length} 篇`, detail: "多源去重后" });
      },
      final: (d) => { if (d.paper_id) setFinalPaper(String(d.paper_id)); },
      error: (d) => { setStatusLine(`出错：${d.message}`); setPhase("error");
        island.emit({ key: "search", kind: "error", title: "检索出错", detail: d.message }); },
    }).catch((e) => { setStatusLine(`请求失败：${e}`); setPhase("error");
      island.emit({ key: "search", kind: "error", title: "检索请求失败", detail: String(e) }); });
    void auto; // auto 闭环沿用旧端点（保持行为）：勾选后同样可下载
  };

  const runAuto = () => {
    if (!query.trim() || phase === "searching") return;
    setPhase("searching");
    setEntries([]);
    setStatusLine("auto 闭环：改写检索词…");
    streamDiscover(query.trim(), {
      status: (d) => setStatusLine(`[${d.stage}] ${d.note}`),
      results: (d) => {
        setEntries((d.entries as unknown as ArxivEntry[]).map((e) => ({
          title: e.title, authors: e.authors, year: Number(e.published?.slice(0, 4)) || 0,
          venue: "", doi: "", arxiv_id: e.arxiv_id, citation_count: null,
          abstract: e.abstract, sources: ["arxiv"], pdf_url: e.pdf_url,
        })));
        setSource(d.source);
        setPhase("done");
      },
      final: (d) => { if (d.paper_id) setFinalPaper(String(d.paper_id)); },
      error: (d) => { setStatusLine(`出错：${d.message}`); setPhase("error"); },
    }, true).catch((e) => { setStatusLine(`请求失败：${e}`); setPhase("error"); });
  };

  const download = async (e: MultiEntry) => {
    const key = e.arxiv_id || e.title;
    if (!e.arxiv_id && !e.pdf_url) {
      setDlState({ key, msg: "无开放 PDF 链接（该条目不可下载，如实标注）" });
      return;
    }
    setPicked(key);
    setDlState({ key, msg: "下载中…" });
    island.emit({ key: "dl", kind: "progress", title: `下载解析《${(e.title || key).slice(0, 24)}》`,
      indeterminate: true });
    try {
      const out = await multiDownload(e.arxiv_id, e.pdf_url);
      if (out.dedup === "exact_file") {
        setDlState({ key, msg: `库中已有同一文件（精确去重复用）` });
        island.emit({ key: "dl", kind: "info", title: "精确去重：已复用库内同一文件" });
      } else {
        setDlState({ key, msg: `解析${out.parse?.status === "done" ? "完成" : "进行中"}` });
        island.emit({ key: "dl", kind: "success", title: "已入库并解析",
          detail: (e.title || key).slice(0, 40) });
      }
      setFinalPaper(out.paper_id);
    } catch (err) {
      setDlState({ key, msg: `失败：${err}` });
      island.emit({ key: "dl", kind: "error", title: "下载失败", detail: String(err) });
    }
  };

  const loadRepro = async (key: string, title: string) => {
    setRepros((prev) => ({ ...prev, [key]: prev[key] ?? [] }));
    const out = await fetchRepro(title);
    if (out.ok) {
      setRepros((prev) => ({ ...prev, [key]: out.repos }));
      island.emit({ key: "repro", kind: "info", title: `复现仓库 ${out.repos.length} 个`,
        detail: title.slice(0, 40) });
    }
  };

  // ---- ② 参考文献下钻（含库内论文含金量闭环） ----
  const [refsText, setRefsText] = useState("");
  const [refsBusy, setRefsBusy] = useState(false);
  const [refsNote, setRefsNote] = useState("");
  const [libRefs, setLibRefs] = useState<{ entries: MultiEntry[]; quality: Record<number, {
    cls: string; weight: number; mention_count: number; examples: string[] }> } | null>(null);
  const [hideCheap, setHideCheap] = useState(true);   // 默认自动剔除凑数引用（可逆）

  const runRefs = () => {
    if (!refsText.trim() || refsBusy) return;
    setRefsBusy(true);
    setEntries([]);
    setLibRefs(null);
    setRefsNote("解析列表并补全元数据中…");
    island.emit({ key: "refs", kind: "progress", title: "参考文献批量补全中", indeterminate: true });
    streamMultiSearch({ references_text: refsText.trim() }, {
      status: (d) => { setRefsNote(d.note);
        island.emit({ key: "refs", kind: "progress", title: "参考文献批量补全中",
          detail: d.note, indeterminate: true }); },
      results: (d) => setEntries(d.entries as MultiEntry[]),
      final: (d) => { setRefsNote(d.note ?? "");
        island.emit({ key: "refs", kind: "success", title: "参考文献补全完成",
          detail: d.note }); },
      error: (d) => { setRefsNote(`出错：${d.message}`);
        island.emit({ key: "refs", kind: "error", title: "补全出错", detail: d.message }); },
    }).catch((e) => { setRefsNote(`请求失败：${e}`);
      island.emit({ key: "refs", kind: "error", title: "补全请求失败", detail: String(e) }); })
      .finally(() => setRefsBusy(false));
  };

  /** 从库内论文导入其参考文献（引用含金量闭环：实质/背景/凑数标注 + 可逆过滤）。 */
  const importLibRefs = async (pid: string) => {
    setRefsNote("读取论文参考文献与引用含金量…");
    try {
      const [docir, quality] = await Promise.all([
        fetch(`${API}/api/papers/${pid}/docir?outline=1`).then((r) => r.json()),
        fetch(`${API}/api/papers/${pid}/ref-quality`).then((r) => r.json()),
      ]);
      const q = quality?.qualities ?? {};
      const entries: MultiEntry[] = (docir?.references ?? []).map((r: {
        index: number; title?: string; raw?: string; arxiv_id?: string; doi?: string;
        authors?: string; year?: number; venue?: string;
      }, i: number) => ({
        title: r.title || r.raw || `（未解析标题 #${r.index}）`,
        authors: r.authors ? r.authors.split(/,| and /).slice(0, 6) : [],
        year: r.year || 0, venue: r.venue || "", doi: r.doi || "",
        arxiv_id: r.arxiv_id || "", citation_count: null,
        abstract: "", sources: ["library"], pdf_url: "",
        raw: r.raw?.slice(0, 160),
        resolved: true,
      }));
      setLibRefs({ entries, quality: q });
      setEntries([]);   // 与粘贴列表互斥展示
      const n = Object.keys(q).length;
      setRefsNote(`已导入 ${entries.length} 条参考文献（含金量覆盖 ${n} 条——有引用句的条目；其余为中性态）`);
      island.emit({ key: "librefs", kind: "success", title: "参考文献导入完成",
        detail: `${entries.length} 条 · 含金量覆盖 ${n} 条` });
    } catch (e) {
      setRefsNote(`导入失败：${e}`);
      island.emit({ key: "librefs", kind: "error", title: "导入失败", detail: String(e) });
    }
  };

  // 过滤时保留原 ref 序号（references.idx），否则 quality[i+1] 会错位到别的条目
  const visibleLibRefs = libRefs
    ? libRefs.entries
        .map((entry, i) => ({ entry, refIdx: i + 1 }))
        .filter(({ refIdx }) => !hideCheap || libRefs.quality[refIdx]?.cls !== "perfunctory")
    : [];

  // ---- ③ 追踪订阅 ----
  const [subs, setSubs] = useState<TrackingSub[]>([]);
  const [items, setItems] = useState<TrackedItem[]>([]);
  const [subName, setSubName] = useState("");
  const [subValue, setSubValue] = useState("");
  const [subType, setSubType] = useState<"keyword" | "author" | "category">("keyword");
  const [trackMsg, setTrackMsg] = useState("");

  const loadTrack = useCallback(async () => {
    try {
      const [s, it] = await Promise.all([
        trackingApi.subs(),
        trackingApi.items({ status: "new" }),
      ]);
      setSubs(s);
      setItems(it);
    } catch { /* 断网时保持空态 */ }
  }, []);

  useEffect(() => { if (zone === "track") void loadTrack(); }, [zone, loadTrack]);

  const addSub = async () => {
    if (!subName.trim() || !subValue.trim()) return;
    try {
      await trackingApi.addSub(subName.trim(), subType, subValue.trim());
      setSubName(""); setSubValue("");
      await loadTrack();
      setTrackMsg("订阅已添加，可立即刷新");
      island.emit({ key: "sub", kind: "success", title: "订阅已添加", detail: "可立即刷新" });
    } catch (e) { setTrackMsg(`添加失败：${e}`); }
  };

  const refreshTrack = async () => {
    setTrackMsg("刷新中…");
    island.emit({ key: "track", kind: "progress", title: "arXiv 追踪刷新中", indeterminate: true });
    try {
      const rs = await trackingApi.refresh();
      const summary = rs.map((r) => `+${r.added}（${r.channel}）`).join(" · ");
      setTrackMsg(`刷新完成：` + summary);
      island.emit({ key: "track", kind: "success", title: "追踪刷新完成", detail: summary });
      await loadTrack();
    } catch (e) {
      setTrackMsg(`刷新失败：${e}`);
      island.emit({ key: "track", kind: "error", title: "追踪刷新失败", detail: String(e) });
    }
  };

  const delSub = async (id: string) => {
    await trackingApi.delSub(id);
    await loadTrack();
  };

  const dismissItem = async (id: string) => {
    await trackingApi.dismiss(id);
    await loadTrack();
  };

  const ingestTracked = async (it: TrackedItem) => {
    setDlState({ key: it.arxiv_id, msg: "下载中…" });
    island.emit({ key: "dl", kind: "progress", title: `下载《${(it.title || "").slice(0, 24)}》`,
      indeterminate: true });
    try {
      const out = await discoverDownload(it.arxiv_id);
      setDlState({ key: it.arxiv_id, msg: "已入库" + (out.dedup ? "（去重复用）" : "") });
      island.emit({ key: "dl", kind: "success", title: "追踪条目已入库",
        detail: (it.title || "").slice(0, 40) });
      setFinalPaper(out.paper_id);
      await trackingApi.dismiss(it.id);
      await loadTrack();
    } catch (e) {
      setDlState({ key: it.arxiv_id, msg: `失败：${e}` });
      island.emit({ key: "dl", kind: "error", title: "下载失败", detail: String(e) });
    }
  };

  // ---- ④ 推荐流 ----
  const [recs, setRecs] = useState<Recommendation[]>([]);
  const [recNote, setRecNote] = useState("");
  const [recBusy, setRecBusy] = useState(false);
  const [voted, setVoted] = useState<Record<string, 1 | -1>>({});

  const loadRecs = async (refresh: boolean) => {
    setRecBusy(true);
    island.emit({ key: "rec", kind: "progress", title: "个性化推荐生成中",
      detail: "库内画像打分:相关性/新近/含金量/复现", indeterminate: true });
    try {
      const out = await recommendApi.list(refresh);
      setRecs(out.recommendations ?? []);
      setRecNote(out.note ?? "");
      island.emit({ key: "rec", kind: "success",
        title: `推荐已就绪 · ${out.recommendations?.length ?? 0} 篇候选`,
        detail: out.note ?? undefined });
    } catch (e) {
      setRecNote(`加载失败：${e}`);
      island.emit({ key: "rec", kind: "error", title: "推荐生成失败", detail: String(e) });
    }
    setRecBusy(false);
  };

  useEffect(() => { if (zone === "rec" && !recs.length) void loadRecs(false); }, [zone]); // eslint-disable-line react-hooks/exhaustive-deps

  const vote = async (r: Recommendation, v: 1 | -1) => {
    if (!r.id) return;
    setVoted((prev) => ({ ...prev, [r.id!]: v }));
    island.emit({ key: "vote", kind: "info", title: v === 1 ? "已标记有用" : "已标记不相关",
      detail: "反馈将实时重加权你的画像" });
    try { await recommendApi.vote(r.id!, v); } catch { /* 失败回滚提示 */ }
  };

  return {
    papers,
    // ①
    query, setQuery, auto, setAuto, phase, statusLine, entries, source,
    picked, dlState, finalPaper, repros, run, runAuto, download, loadRepro,
    // ②
    refsText, setRefsText, refsBusy, refsNote, libRefs, hideCheap, setHideCheap,
    visibleLibRefs, runRefs, importLibRefs,
    // ③
    subs, items, subName, setSubName, subValue, setSubValue, subType, setSubType,
    trackMsg, addSub, refreshTrack, delSub, dismissItem, ingestTracked,
    // ④
    recs, recNote, recBusy, voted, loadRecs, vote,
  };
}
