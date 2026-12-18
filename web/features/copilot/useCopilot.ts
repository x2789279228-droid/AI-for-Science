"use client";

/** Copilot 域逻辑（R14 自 app/copilot/page.tsx 逐字迁出，模块六）：
 *  ① 写作框架（streamWriting + MD/HTML 导出）/ ② CSV 可视化（数据集上传/图表生成）
 *  ③ 中→英学术翻译 / ④ 拓扑图脚本。视觉组件（EChart/Radar3D/Mermaid）留页面。 */
import { useEffect, useState } from "react";
import {
  ChartOut, DatasetMeta, DiagramOut, WritingOut, buildChart, datasetApi,
  generateDiagram, listPapers, streamWriting, zh2enTranslate,
} from "@/lib/api";
import type { Paper } from "@/lib/api";

export function useCopilot(tab: string) {
  const [papers, setPapers] = useState<Paper[]>([]);

  useEffect(() => { listPapers().then(setPapers).catch(() => {}); }, []);

  // ---- ① 写作框架 ----
  const [idea, setIdea] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [writing, setWriting] = useState<WritingOut | null>(null);
  const [writeNote, setWriteNote] = useState("");
  const [busy, setBusy] = useState(false);

  const runWriting = () => {
    if (!idea.trim() || !picked.length || busy) return;
    setBusy(true);
    setWriting(null);
    setWriteNote("构建 References 白名单…");
    let terminal = false;   // final/error 是否到达：EOF 无终帧（后端重启/代理断流）→ busy 必须复位
    streamWriting(idea.trim(), picked, {
      status: (d) => setWriteNote(d.note),
      final: (d) => { terminal = true; setWriting(d); setWriteNote(`完成：白名单 ${d.references.whitelist_size} 条 · 正文引用 ${d.references.used.length} 条`); setBusy(false); },
      error: (d) => { terminal = true; setWriteNote(`出错：${d.message}`); setBusy(false); },
    }).then(() => {
      if (terminal) return;
      setWriteNote("出错：连接中断，写作流未返回终态");
      setBusy(false);
    }).catch((e) => { setWriteNote(`请求失败：${e}`); setBusy(false); });
  };

  const exportWriting = (fmt: "md" | "html") => {
    if (!writing) return;
    const content = fmt === "md" ? writing.content_md
      : `<!doctype html><meta charset="utf-8"><body style="font-family:sans-serif;max-width:820px;margin:auto;line-height:1.8"><pre style="white-space:pre-wrap">${writing.content_md.replace(/</g, "&lt;")}</pre></body>`;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([content], { type: `text/${fmt};charset=utf-8` }));
    a.download = `draft.${fmt}`;
    a.click();
    // 延迟回收：click() 后同步 revoke 会取消部分浏览器（Firefox/Safari）刚发起的下载
    window.setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
  };

  // ---- ② 数据可视化 ----
  const [datasets, setDatasets] = useState<DatasetMeta[]>([]);
  const [dsId, setDsId] = useState("");
  const [chart, setChart] = useState<ChartOut | null>(null);
  const [chartType, setChartType] = useState<
    "table" | "line" | "bar" | "radar" | "radar3d" | "scatter3d">("bar");
  const [xCol, setXCol] = useState("");
  const [yCols, setYCols] = useState<string[]>([]);
  const [vizNote, setVizNote] = useState("");

  const loadDatasets = () => datasetApi.list().then(setDatasets).catch(() => {});
  useEffect(() => { if (tab === "viz" && !datasets.length) void loadDatasets(); }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const ds = datasets.find((d) => d.id === dsId);
    if (ds) {
      setXCol(ds.columns[0]?.name ?? "");
      setYCols(ds.columns.filter((c) => c.dtype === "number").map((c) => c.name));
    }
  }, [dsId, datasets]);

  const uploadCsv = async (f: File | null) => {
    if (!f) return;
    setVizNote("上传并校验中…");
    try {
      const out = await datasetApi.upload(f);
      setVizNote(`已上传 ${out.name}（${out.row_count} 行${out.note ? " · " + out.note : ""}）`);
      await loadDatasets();
      setDsId(out.id);
    } catch (e) { setVizNote(`上传失败：${e}`); }
  };

  const runChart = async () => {
    if (!dsId) return;
    setVizNote("生成中…");
    try {
      const out = await buildChart({ dataset_id: dsId, chart_type: chartType,
        x: xCol || undefined, y: yCols });
      setChart(out);
      setVizNote("");
    } catch (e) { setVizNote(`出错：${e}`); }
  };

  // ---- ③ 学术翻译 ----
  const [zhText, setZhText] = useState("");
  const [enOut, setEnOut] = useState("");
  const [trNote, setTrNote] = useState("");

  const runTranslate = async () => {
    if (!zhText.trim()) return;
    setTrNote("翻译中（中→英 · 学术语体 · 公式/引用保留）…");
    setEnOut("");
    try {
      const out = await zh2enTranslate(zhText.trim());
      setEnOut(out.translation);
      setTrNote(out.ok ? "完成" : `未能交付：${out.reason ?? "翻译不可用"}`);
    } catch (e) { setTrNote(`出错：${e}`); }
  };

  // ---- ④ 拓扑图 ----
  const [archDesc, setArchDesc] = useState("");
  const [diagram, setDiagram] = useState<DiagramOut | null>(null);
  const [dgNote, setDgNote] = useState("");
  const dgGuardrail = (diagram as (DiagramOut & { guardrail?: string }) | null)?.guardrail;

  const runDiagram = async () => {
    if (!archDesc.trim()) return;
    setDgNote("解析架构描述…");
    try {
      const out = await generateDiagram(archDesc.trim());
      setDiagram(out);
      const guard = (out as DiagramOut & { guardrail?: string }).guardrail;
      setDgNote(`完成：${out.spec.nodes.length} 节点 · ${out.spec.edges.length} 边`
        + (guard ? `（LLM 不可用，已规则降级：${guard}）` : ""));
    } catch (e) { setDgNote(`出错：${e}`); }
  };

  return {
    papers,
    idea, setIdea, picked, setPicked, writing, writeNote, busy,
    runWriting, exportWriting,
    datasets, dsId, setDsId, chart, chartType, setChartType,
    xCol, setXCol, yCols, setYCols, vizNote,
    uploadCsv, runChart,
    zhText, setZhText, enOut, trNote, runTranslate,
    archDesc, setArchDesc, diagram, dgNote, dgGuardrail, runDiagram,
  };
}
