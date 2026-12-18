"use client";

import { useCallback, useEffect, useState } from "react";
import { API, Health, fetchHealth } from "@/lib/api";
import { AlertCircle } from "@/components/icons";

interface LogRow {
  id: number; ts: number; module: string; model: string; question: string;
  prompt_tokens: number; completion_tokens: number; latency_ms: number; guardrail: string;
  prompt_version?: string;
}

interface PromptCatalogItem {
  module: string; version: string; changelog: string[];
  slots: Record<string, string[]>;
}

interface VersionDist { version: string; n: number }

/** Guardrail 徽章：无事件 → 中性灰；有拦截/修正事件 → warn。 */
const guardrailBadge = (g: string) =>
  g ? <span className="badge warn">{g}</span> : <span className="badge gray">—</span>;

export default function AuditPage() {
  const [logs, setLogs] = useState<LogRow[]>([]);
  const [versions, setVersions] = useState<VersionDist[]>([]);
  const [catalog, setCatalog] = useState<PromptCatalogItem[]>([]);
  const [variant, setVariant] = useState("default");
  const [info, setInfo] = useState<(Partial<Health> & { llm_available?: boolean; dense_enabled?: boolean }) | undefined>();
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);   // 后端不可用 ≠ 空日志，要显式区分

  const load = useCallback(() => {
    setLoading(true);
    setFailed(false);
    fetch(`${API}/api/audit/prompts?limit=100`, { cache: "no-store" })
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      }).then((d) => {
        setLogs(d.logs ?? []);
        setVersions(d.prompt_versions ?? []);
        setCatalog(d.prompt_catalog ?? []);
        setVariant(d.prompt_variant ?? "default");
        setInfo((prev) => ({ ...(prev ?? ({} as Health)), llm_available: d.llm_available, dense_enabled: d.dense_enabled }));
      })
      .catch(() => setFailed(true))
      .finally(() => setLoading(false));
    fetchHealth().then(setInfo).catch(() => {});
  }, []);

  useEffect(() => { load(); }, [load]);

  return (
    <div className="page">
      <div className="page-inner">
        <div className="page-head">
          <div className="page-head-main">
            <h1>透明度中心</h1>
            <span className="page-sub">Prompt 审计</span>
          </div>
        </div>

        <div className="card">
          <div className="au-status">
            <span className={`chip ${info?.llm_available ? "ok" : "warn"}`}>
              LLM {info?.llm_available ? `就绪（${info.llm?.model ?? ""}）` : "不可用 · 抽取式降级"}
            </span>
            <span className={`chip ${info?.dense ? "ok" : "warn"}`}>
              Dense 检索 {info?.dense ? "开" : "关（BM25 单路）"}
            </span>
            {/* 只载入最近一批（limit=100）：如实写「本次载入」，不冒充累计总量 */}
            <span className="chip">本次载入最近 {logs.length} 条调用</span>
            <span className="chip">A/B 档位 PROMPT_VARIANT={variant}</span>
          </div>
        </div>

        <div className="card">
          <h2>Prompt 版本目录（app/prompts/*.yaml · 改一字 bump 一次版本）</h2>
          {failed && (
            <div className="kv">
              <AlertCircle size={14} />
              {" "}审计端点不可用——请确认 API 已启动后重试。
              <button type="button" className="mini-btn" onClick={load}>重试</button>
            </div>
          )}
          {loading && !failed && <p className="kv muted">加载审计数据中…</p>}
          {!loading && !failed && catalog.length === 0 && <p className="kv muted">未加载到 YAML prompt 目录。</p>}
          <div className="au-catalog">
            {catalog.map((c) => (
              <div key={c.module} className="row-item">
                <div className="row-main">
                  <div className="row-title">
                    {c.module}.yaml <span className="chip ok num">v{c.version}</span>
                  </div>
                  <div className="row-meta">{c.changelog.join(" · ")}</div>
                  <div className="row-meta">
                    槽位：{Object.entries(c.slots).map(([v, slots]) => `${v}: ${slots.join(" / ")}`).join(" ｜ ")}
                  </div>
                </div>
              </div>
            ))}
          </div>
          {versions.length > 0 && (
            <div className="au-versions">
              <b>调用版本分布：</b>
              {versions.map((v) => (
                <span key={v.version} className="chip num">{v.version} × {v.n}</span>
              ))}
            </div>
          )}
        </div>

        <div className="card">
          <h2>调用日志（时间 / 模块 / 模型 / Prompt 版本 / Token / 耗时 / Guardrail）</h2>
          <div className="au-table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>时间</th><th>模块</th><th>模型</th><th>Prompt版本</th><th>输入tok</th><th>输出tok</th>
                  <th>耗时ms</th><th>Guardrail</th>
                </tr>
              </thead>
              <tbody>
                {logs.map((l) => (
                  <tr key={l.id}>
                    <td className="num">{new Date(l.ts * 1000).toLocaleTimeString()}</td>
                    <td>{l.module}</td>
                    <td>{l.model || "—"}</td>
                    <td className="mono">{l.prompt_version || "legacy"}</td>
                    <td className="num">{l.prompt_tokens || "—"}</td>
                    <td className="num">{l.completion_tokens || "—"}</td>
                    <td className="num">{l.latency_ms || "—"}</td>
                    <td>{guardrailBadge(l.guardrail || "")}</td>
                  </tr>
                ))}
                {!loading && !failed && logs.length === 0 && <tr><td colSpan={8}>暂无调用记录。</td></tr>}
                {loading && !failed && logs.length === 0 && <tr><td colSpan={8}>加载中…</td></tr>}
                {failed && <tr><td colSpan={8}>调用日志不可用（端点异常，见上方错误提示）。</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
