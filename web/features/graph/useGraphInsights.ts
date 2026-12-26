"use client";

/** 图谱洞察域（R14 自 app/graph/page.tsx 逐字迁出，模块五 P0-2/P0-3 + 社区综述 +
 *  研究缝隙）：四组 SSE 动作（领域综述/社区综述/外部核查/缝隙分析）与
 *  综述 MD 导出。graph/activeIds/commId 经 latest-ref 读当次渲染闭包。 */
import { useRef, useState } from "react";
import {
  FutureCheckItem, IdeaItem, SurveySection,
  streamCommunitySummary, streamFutureChecks, streamIdeas, streamSurvey,
} from "@/lib/api";
import { useIsland } from "@/lib/island";

export interface GraphInsightsOpts {
  hasGraph: boolean;          // 原 runSummary/runIdeas 的 graph 非空守卫
  graphNodes: string[];       // 社区综述/缝隙分析取图内节点
  activeIds: string[];        // 领域综述/外部核查取批量选择
  commId: number;
}

export function useGraphInsights(opts: GraphInsightsOpts) {
  const optsRef = useRef(opts);
  optsRef.current = opts;
  const island = useIsland();

  // 整批领域综述
  const [surveySections, setSurveySections] = useState<SurveySection[]>([]);
  const [surveyNote, setSurveyNote] = useState("");
  const [surveying, setSurveying] = useState(false);
  const [surveyCached, setSurveyCached] = useState(false);

  // 外部进展核查
  const [checks, setChecks] = useState<FutureCheckItem[] | null>(null);
  const [checkMsg, setCheckMsg] = useState("");

  // 社区综述
  const [summary, setSummary] = useState("");
  const [claims, setClaims] = useState<Record<string, unknown>[]>([]);
  const [anchors, setAnchors] = useState<Record<string, unknown>>({});
  const [summarizing, setSummarizing] = useState(false);
  const [guardrails, setGuardrails] = useState<string[]>([]);

  // Future Work
  const [ideas, setIdeas] = useState<{ solved: IdeaItem[]; open: IdeaItem[] } | null>(null);
  const [ideasMsg, setIdeasMsg] = useState("");
  const [ideasBusy, setIdeasBusy] = useState(false);   // 在途标志（原误用 ideasMsg 当 guard，跑过一次按钮就死）

  const runSummary = () => {
    if (summarizing || !optsRef.current.hasGraph) return;
    const { graphNodes, commId } = optsRef.current;
    setSummarizing(true);
    setSummary("");
    setClaims([]);
    setGuardrails([]);
    island.emit({ key: "summary", kind: "progress", title: `社区 ${commId} 综述生成中`,
      detail: "逐论断经 ClaimTrace 标注（不回写）", indeterminate: true });
    let terminal = false;   // final/error 是否到达：EOF 无终帧（后端重启/代理断流）→ busy 必须复位
    streamCommunitySummary(graphNodes, commId, {
      delta: (d) => setSummary((prev) => prev + d.text),
      final: (d) => {
        terminal = true;
        setSummary(d.summary);
        setClaims(d.claims ?? []);
        setAnchors(d.anchors ?? {});
        setGuardrails(d.guardrails ?? []);
        setSummarizing(false);
        island.emit({ key: "summary", kind: "success", title: `社区 ${commId} 综述完成`,
          detail: `${d.claims?.length ?? 0} 条论断已标注` });
      },
      error: (d) => { terminal = true; setSummary(`（出错：${d.message}）`); setSummarizing(false);
        island.emit({ key: "summary", kind: "error", title: "社区综述失败", detail: d.message }); },
      done: () => setSummarizing(false),
    }).then(() => {
      if (terminal) return;
      setSummarizing(false);
      setSummary((prev) => `${prev ? prev + "\n" : ""}（连接中断：综述流未返回终态）`);
      island.emit({ key: "summary", kind: "error", title: "社区综述连接中断", detail: "流提前结束，请重试" });
    }).catch((e) => { setSummary(`（请求失败：${e}）`); setSummarizing(false);
      island.emit({ key: "summary", kind: "error", title: "社区综述请求失败", detail: String(e) }); });
  };

  const runIdeas = () => {
    if (!optsRef.current.hasGraph || ideasBusy) return;
    setIdeasBusy(true);
    setIdeasMsg("扫描 Conclusion/Limitation…");
    island.emit({ key: "ideas", kind: "progress", title: "研究缝隙分析中",
      detail: "Future Work 去重过滤", indeterminate: true });
    let terminal = false;
    streamIdeas(optsRef.current.graphNodes, {
      status: (d) => { setIdeasMsg(d.note);
        island.emit({ key: "ideas", kind: "progress", title: "研究缝隙分析中",
          detail: d.note, indeterminate: true }); },
      final: (d) => { terminal = true; setIdeas({ solved: d.solved, open: d.open });
        setIdeasMsg(`共 ${d.total} 条想法`);
        island.emit({ key: "ideas", kind: "success", title: `缝隙分析完成 · ${d.total} 条想法`,
          detail: `${d.open.length} 条 open · ${d.solved.length} 条已有进展` }); },
      error: (d) => { terminal = true; setIdeasMsg(`出错：${d.message}`);
        island.emit({ key: "ideas", kind: "error", title: "缝隙分析失败", detail: d.message }); },
      done: () => { },
    }).then(() => {
      if (terminal) return;
      setIdeasMsg("出错：连接中断，分析流未返回终态");
      island.emit({ key: "ideas", kind: "error", title: "缝隙分析连接中断", detail: "流提前结束，请重试" });
    }).catch((e) => { setIdeasMsg(`请求失败：${e}`);
      island.emit({ key: "ideas", kind: "error", title: "缝隙分析请求失败", detail: String(e) }); })
      .finally(() => setIdeasBusy(false));
  };

  // ---- 模块五 P0-2：整批领域综述（SSE 流式，五节结构） ----
  const runSurvey = () => {
    if (surveying || optsRef.current.activeIds.length < 2) return;
    const { activeIds } = optsRef.current;
    setSurveying(true);
    setSurveySections([]);
    setSurveyCached(false);
    setSurveyNote("收集证据…");
    island.emit({ key: "survey", kind: "progress", title: `领域综述生成中（${activeIds.length} 篇）`,
      detail: "五节结构 · SSE 流式", indeterminate: true });
    let terminal = false;   // final/error 是否到达：EOF 无终帧 → surveying 必须复位
    streamSurvey(activeIds, {
      status: (d) => { setSurveyNote(d.note);
        island.emit({ key: "survey", kind: "progress", title: "领域综述生成中",
          detail: d.note, indeterminate: true }); },
      delta: (d) => setSurveySections((prev) => {
        const i = prev.findIndex((s) => s.title === d.section);
        if (i >= 0) {
          const cp = [...prev];
          cp[i] = { ...cp[i], content: cp[i].content + d.text };
          return cp;
        }
        return [...prev, { title: d.section, content: d.text, claims: [], anchors: {} }];
      }),
      final: (d) => {
        terminal = true;
        setSurveySections(d.sections);
        setSurveyCached(Boolean(d.cached));
        setSurveyNote(`完成：${d.sections.length} 节 · ${Array.isArray(d.stats?.years) ? `${d.stats.years[0]}–${d.stats.years[1]}` : ""}`);
        setSurveying(false);
        island.emit({ key: "survey", kind: "success",
          title: `领域综述完成 · ${d.sections.length} 节`,
          detail: d.cached ? "缓存命中" : undefined });
      },
      error: (d) => { terminal = true; setSurveyNote(`出错：${d.message}`); setSurveying(false);
        island.emit({ key: "survey", kind: "error", title: "领域综述失败", detail: d.message }); },
    }).then(() => {
      if (terminal) return;
      setSurveying(false);
      setSurveyNote("出错：连接中断，综述流未返回终态");
      island.emit({ key: "survey", kind: "error", title: "领域综述连接中断", detail: "流提前结束，请重试" });
    }).catch((e) => { setSurveyNote(`请求失败：${e}`); setSurveying(false);
      island.emit({ key: "survey", kind: "error", title: "综述请求失败", detail: String(e) }); });
  };

  const exportSurveyMd = () => {
    const md = "# 领域综述（自动生成 · 机器草稿）\n\n"
      + surveySections.map((s) => `## ${s.title}\n\n${s.content}`).join("\n\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([md], { type: "text/markdown" }));
    a.download = "survey.md";
    a.click();
    // 延迟回收：click() 后同步 revoke 会取消部分浏览器（Firefox/Safari）刚发起的下载
    window.setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
  };

  // ---- 模块五 P0-3：外部最新进展核查 ----
  const runChecks = () => {
    if (checkMsg && checks) { setChecks(null); setCheckMsg(""); return; }
    setCheckMsg("抽取并去重 Future Work…");
    setChecks(null);
    island.emit({ key: "checks", kind: "progress", title: "外部进展核查中",
      detail: "S2 证据 · open_unverified 诚实态", indeterminate: true });
    streamFutureChecks(optsRef.current.activeIds, {
      status: (d) => { setCheckMsg(d.note);
        island.emit({ key: "checks", kind: "progress", title: "外部进展核查中",
          detail: d.note, indeterminate: true }); },
      final: (d) => { setChecks(d.items); setCheckMsg(`共 ${d.total} 条（外部证据：S2）`);
        island.emit({ key: "checks", kind: "success", title: `核查完成 · ${d.total} 条`,
          detail: "外部证据:S2" }); },
      error: (d) => { setCheckMsg(`出错：${d.message}`);
        island.emit({ key: "checks", kind: "error", title: "核查失败", detail: d.message }); },
    }).catch((e) => { setCheckMsg(`请求失败：${e}`);
      island.emit({ key: "checks", kind: "error", title: "核查请求失败", detail: String(e) }); });
  };

  return {
    surveySections, setSurveySections, surveyNote, setSurveyNote,
    surveying, surveyCached, checks, checkMsg,
    summary, claims, anchors, summarizing, guardrails, ideas, ideasMsg, ideasBusy,
    runSummary, runIdeas, runSurvey, runChecks, exportSurveyMd,
  };
}
