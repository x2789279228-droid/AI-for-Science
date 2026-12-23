"use client";

/**
 * 动态分析卡（图谱动态化）：/api/graph 的 dynamics 块的可视化——
 * 社区演化（演化线 + 事件时间线）/ 研究谱系（主路径链）/ 主题爆发（Kleinberg 爆发词）。
 * 挂在画布卡之下（首屏不变）；三段全部复用 card / chip / badge / kv 基元与现有令牌。
 * 点演化线 / 主线 / 主线网络 → 画布高亮（useGraphCanvas.highlight，不重建不重排；同一项再点一次取消）；
 * 高亮状态由页面持有（画布右上角的「取消高亮」与本卡共用）。titles 取完整论文列表——
 * 爆发词的相关论文可能是孤立节点，不在图谱节点里。三块都是计算结果而非文献证据。 */
import { Fragment } from "react";
import { ChevronDown } from "@/components/icons";
import type { GraphDynamics, LineagePath } from "@/lib/api";
import { BURST_LEVEL, burstWidth, eventText, threadName, vizVar } from "@/features/graph/dynamics";

const KIND_LABEL: Record<LineagePath["kind"], string> =
  { global: "全局主线", local: "局部主线", key_route: "关键路线" };

export default function DynamicsCard({ dynamics, titles, open, activeKey, onPick, onClear, onToggle }: {
  dynamics: GraphDynamics; titles: ReadonlyMap<string, string>;
  open: boolean;
  /** 当前高亮项（thread:<id> | path:<id> | network）；同一项再点一次 = 取消高亮 */
  activeKey: string | null;
  onPick: (key: string, ids: readonly string[]) => void;
  onClear: () => void;
  onToggle: () => void;
}) {
  const evo = dynamics.evolution;
  const lin = dynamics.lineage;
  const bur = dynamics.bursts;
  const title = (id: string) => titles.get(id) ?? id;
  // 相关论文标题：截短，免得长标题把爆发卡撑高
  const short = (t: string) => (t.length > 28 ? `${t.slice(0, 28)}…` : t);
  const maxWeight = Math.max(0, ...(bur?.items ?? []).map((b) => b.weight));
  const span = (ys: number[] | undefined) => (ys?.length ? `${ys[0]}–${ys[ys.length - 1]}` : "");

  return (
    <div id="dynamics" className="card card-in" data-testid="graph-dynamics"
      style={{ ["--i" as string]: 2 }}>
      <div className="gp-card-head">
        <h2>动态分析
          <span className="chip">社区演化 · 研究谱系 · 主题爆发</span>
          <span className="chip">计算结果，非文献证据</span>
        </h2>
        <div className="gp-card-actions">
          {activeKey && <button className="mini-btn" onClick={onClear}>取消高亮</button>}
          <button className="mini-btn" onClick={onToggle} aria-expanded={open}>
            <ChevronDown size={13} className={open ? "gp-chev" : "gp-chev gp-chev-closed"} />
            {open ? "收起" : "展开"}
          </button>
        </div>
      </div>
      {open && (
        <>
          {/* ① 社区演化：演化线（色点 = 该线最终社区的画布色）+ 事件时间线 */}
          <section className="gp-section" data-testid="dyn-evo">
            <h3 className="gp-h3">社区演化
              <span className="chip num">{span(evo?.years)} · 演化线 {evo?.threads.length ?? 0}</span>
            </h3>
            {evo?.status === "ok" ? (
              <>
                <p className="kv gp-dyn-hint">点一条演化线 → 画布高亮其成员；拖动上方时间机可看到社区随年份生长</p>
                <div className="gp-evo-threads">
                  {evo.threads.map((t) => (
                    <button key={t.id} type="button"
                      className={`gp-evo-thread${activeKey === `thread:${t.id}` ? " on" : ""}`}
                      onClick={() => onPick(`thread:${t.id}`, t.members)}>
                      <i className="gp-evo-dot" style={{ background: vizVar(t.color_index) }} aria-hidden="true" />
                      <b>{threadName(dynamics, t.id)}</b>
                      <span className="row-meta">{t.first_year}–{t.last_year} · 峰值 {t.peak} 篇</span>
                      {t.terms.slice(0, 3).map((w) => <span key={w} className="chip">{w}</span>)}
                    </button>
                  ))}
                </div>
                <ol className="gp-evo-timeline">
                  {evo.events.slice(-12).map((e, i) => (
                    <li key={i}><span className="chip num">{e.year}</span>{eventText(dynamics, e)}</li>
                  ))}
                </ol>
              </>
            ) : (
              <p className="kv">{evo?.status === "no_years" ? "论文缺少发表年份，无法做社区演化。"
                : evo?.caveat || "引用边不足，未做社区演化。"}</p>
            )}
            {evo?.status === "ok" && evo.caveat && <p className="kv gp-dyn-caveat">{evo.caveat}</p>}
          </section>

          {/* ② 研究谱系：主路径链（被引 → 引用），条长 = 遍历权重 */}
          <section className="gp-section" data-testid="dyn-lineage">
            <h3 className="gp-h3">研究谱系
              <span className="chip num">
                {lin?.edge_count ?? 0} 条库内引用边{lin?.max_generation ? ` · ${lin.max_generation + 1} 代` : ""}
              </span>
            </h3>
            {lin?.status === "ok" ? (
              <>
                <p className="kv gp-dyn-hint">点一条主线 → 画布高亮这条线上的论文与引用边
                  {lin.network.nodes.length > 0 && (
                    <>
                      {" · "}
                      <button type="button" className={`mini-btn${activeKey === "network" ? " on" : ""}`}
                        onClick={() => onPick("network", lin.network.nodes)}>
                        高亮主线网络（{lin.network.nodes.length} 篇）
                      </button>
                    </>
                  )}
                </p>
                <ol className="gp-paths">
                  {lin.paths.map((p) => (
                    <li key={p.id} className={`gp-path-row${activeKey === `path:${p.id}` ? " on" : ""}`}>
                      <button type="button" className="gp-path-btn" aria-pressed={activeKey === `path:${p.id}`}
                        onClick={() => onPick(`path:${p.id}`, p.papers)}>
                        <span className="gp-path-head">
                          <span className="chip">{KIND_LABEL[p.kind] ?? p.kind}</span>
                          <span className="row-meta">{p.papers.length} 篇 · {span(p.years as number[])}{p.terms.length ? ` · ${p.terms.slice(0, 3).join(" / ")}` : ""}</span>
                        </span>
                        <span className="gp-bar" aria-hidden="true">
                          <i style={{ width: `${Math.round(p.weight_norm * 100)}%` }} />
                        </span>
                        <span className="gp-path-chain">
                          {p.papers.map((id, i) => (
                            <Fragment key={id}>
                              {i > 0 && <span className="gp-path-arrow" aria-hidden="true">→</span>}
                              <span className="chip" title={title(id)}>{p.labels[i] ?? title(id)}</span>
                            </Fragment>
                          ))}
                        </span>
                      </button>
                    </li>
                  ))}
                </ol>
              </>
            ) : (
              <p className="kv">{lin?.caveat || "引用边不足，未做主路径分析。"}</p>
            )}
            {lin?.status === "ok" && lin.caveat && <p className="kv gp-dyn-caveat">{lin.caveat}</p>}
          </section>

          {/* ③ 主题爆发：Kleinberg 爆发词（语料 = 参考文献标题 + 库内论文标题摘要） */}
          <section className="gp-section" data-testid="dyn-bursts">
            <h3 className="gp-h3">主题爆发
              <span className="chip num">{bur?.corpus.docs ?? 0} 条有年份文献 · {span(bur?.corpus.years)}</span>
            </h3>
            {bur?.items.length ? (
              <>
                <ul className="gp-bursts">
                  {bur.items.map((b) => (
                    <li key={`${b.term}-${b.start}`} className="gp-burst">
                      <div className="gp-burst-head">
                        <b>{b.term}</b>
                        <span className="chip num">{b.start}–{b.end}</span>
                        <span className={`badge ${b.level === 3 ? "warn" : b.level === 2 ? "ok" : "gray"}`}>
                          {BURST_LEVEL[b.level] ?? b.level}
                        </span>
                        {b.still_active && <span className="chip ok">进行中</span>}
                      </div>
                      <div className="gp-bar" role="img" aria-label={`「${b.term}」爆发强度`}>
                        <i style={{ width: `${burstWidth(b.weight, maxWeight)}%` }} />
                      </div>
                      <p className="row-meta">{b.hits} 次 / {b.docs} 篇 · 基线 {(b.base * 100).toFixed(1)}%</p>
                      {b.related.length > 0 && (
                        <p className="row-meta">
                          引用这些文献的库内论文：{b.related.slice(0, 2).map((id) => short(title(id))).join("、")}
                          {b.related.length > 2 ? ` 等 ${b.related.length} 篇` : ""}
                        </p>
                      )}
                    </li>
                  ))}
                </ul>
                {bur.timeline.some((t) => t.terms.length > 0) && (
                  <ol className="gp-evo-timeline gp-evo-wrap" aria-label="逐年主题词">
                    {bur.timeline.filter((t) => t.terms.length > 0).map((t) => (
                      <li key={t.year}><span className="chip num">{t.year}</span>{t.terms.join(" · ")}</li>
                    ))}
                  </ol>
                )}
              </>
            ) : (
              <p className="kv">未检出显著的爆发主题。{bur?.caveat}</p>
            )}
            {!!bur && bur.items.length > 0 && bur.caveat && (
              <p className="kv gp-dyn-caveat">{bur.caveat}</p>
            )}
          </section>
        </>
      )}
    </div>
  );
}
