"use client";

/**
 * 检索发现（模块四，四区改造）：
 * ① 搜索区：方向关键词 → arXiv+S2+OpenAlex 多源去重（断网 tool_cache 回放）；
 * ② 参考文献下钻：BibTeX/RIS/纯文本列表 → S2 batch 补全 → 勾选下载；
 * ③ 追踪订阅：关键词/作者/分类 → Sickle/Atom 定时刷新 → 新论文候选；
 * ④ 推荐流：本地库画像打分（相关性/新近/引用含金量/GitHub 复现风险分）+ 理由 + 赞踩。
 * 卡片显示：来源徽章 · 被引 · 引用含金量（有引用句时）· 复现风险分（启发式）· 推荐理由。
 * v4 清言式设计系统：页头 page-head + tabs 标签页 + 卡片/行基元，样式见 styles/pages/discover.css。
 * R14 功能化：四区状态与动作外迁 features/discover/useDiscover；本页保留
 * tabs、结果行与四区面板组合（行为逐字保留）。
 */
import { useState } from "react";
import Link from "next/link";
import { AlertCircle, ArrowRight, GitBranch, Pin, Spark, ThumbsDown, ThumbsUp } from "@/components/icons";
import type { MultiEntry } from "@/lib/api";
import { useDiscover } from "@/features/discover/useDiscover";

type Zone = "search" | "refs" | "track" | "rec";

const ZONES: [Zone, string][] = [
  ["search", "① 多源搜索"], ["refs", "② 参考文献下钻"],
  ["track", "③ arXiv 追踪"], ["rec", "④ 个性化推荐"],
];

export default function DiscoverPage() {
  const [zone, setZone] = useState<Zone>("search");
  const d = useDiscover(zone);

  /** 检索 / 补全结果行（搜索区与粘贴列表共用；右侧 mini-btn 操作）。 */
  const entryRow = (e: MultiEntry, idxKey?: string, idx = 0) => {
    const key = idxKey ?? e.arxiv_id ?? e.title;
    const unresolved = e.resolved === false;
    return (
      <div className={`row-item card-in${unresolved ? " ds-row-soft" : ""}`} key={key}
        style={{ ["--i" as string]: idx }}>
        <div className="row-main">
          <div className="row-title">{e.title || e.raw || "（未解析标题）"}</div>
          {(e.authors?.length ?? 0) > 0 && <p className="row-meta">{e.authors.join(" · ")}</p>}
          <div className="ds-meta">
            {e.sources.map((s) => <span key={s} className="chip">{s}</span>)}
            {e.venue && <span className="chip">{e.venue}</span>}
            {typeof e.citation_count === "number" && (
              <span className="chip" title="引用含金量信号（S2/OpenAlex）">被引 {e.citation_count}</span>
            )}
            {e.arxiv_id && <span className="chip mono">{e.arxiv_id}</span>}
            {(d.repros[key] ?? []).map((r) => (
              <span key={r.repo} className="chip ok"
                title={`启发式复现风险分（stars/活跃度/许可证加权，不代表代码可复现） · ${r.url} · stars ${r.stars} · license ${r.license || "-"}`}>
                <GitBranch size={12} /> {r.repo} · 复现风险分 {r.repro_score ?? "-"}
              </span>
            ))}
            {unresolved && <span className="chip warn">未解析（如实标注，不冒充）</span>}
          </div>
          {e.abstract && <p className="ds-abs">{e.abstract.slice(0, 220)}…</p>}
          {d.dlState && d.dlState.key === key && <p className="row-meta">{d.dlState.msg}</p>}
        </div>
        <div className="row-actions">
          {!unresolved && (
            <button className={`mini-btn${d.picked === key ? " ds-on" : ""}`}
              onClick={() => void d.download(e)}
              disabled={!!d.dlState && d.dlState.key !== key}>
              {d.picked === key ? "已选择" : (e.arxiv_id ? "下载并解析" : "下载开放 PDF")}
            </button>
          )}
          <button className="mini-btn" onClick={() => void d.loadRepro(key, e.title)}>查复现风险</button>
        </div>
      </div>
    );
  };

  /** 状态行：出错用 alert，其余用弱文字。文案一律来自状态（不改写）。 */
  const statusView = (line: string, err: boolean) => err ? (
    <p className="alert ds-status"><AlertCircle size={16} /> {line}</p>
  ) : (
    <p className="row-meta ds-status">{line}</p>
  );

  return (
    <div className="page">
      <div className="page-inner">
        <div className="page-head">
          <div className="page-head-main">
            <h1>检索 · 追踪 · 推荐</h1>
            <span className="page-sub">多源下钻 / arXiv 追踪 / 可解释推荐</span>
          </div>
        </div>

        <div className="tabs">
          {ZONES.map(([z, label]) => (
            <button key={z} type="button" className={`tab${zone === z ? " on" : ""}`}
              aria-pressed={zone === z} onClick={() => setZone(z)}>{label}</button>
          ))}
        </div>

        {zone === "search" && (
          <>
            <div className="card">
              <h2>多源搜索</h2>
              <p className="ds-lead">
                三源检索（arXiv Atom / Semantic Scholar / OpenAlex，DOI→arXiv→标题归一去重）→
                勾选下载 → 解析 → 检索闭环。断网时各源独立回放缓存。
              </p>
              <div className="input-row">
                <input className="input lg" value={d.query} onChange={(e) => d.setQuery(e.target.value)}
                  aria-label="研究方向检索"
                  onKeyDown={(e) => {
                    // IME 组合中的 Enter 是选字确认，不得触发检索
                    if (e.key === "Enter" && !e.nativeEvent.isComposing) d.run();
                  }}
                  placeholder="研究方向，如：线性注意力 Mamba（arXiv + Semantic Scholar + OpenAlex 三源去重）" />
                <button className="btn" onClick={() => d.run()} disabled={d.phase === "searching"}>
                  {d.phase === "searching" ? "检索中…" : "多源检索"}
                </button>
              </div>
              <div className="ds-opt-row">
                <label className="check-chip">
                  <input type="checkbox" checked={d.auto} onChange={(e) => d.setAuto(e.target.checked)} />
                  <span>auto 闭环</span>
                </label>
                {d.auto && (
                  <button className="mini-btn" onClick={d.runAuto}>
                    一次闭环（下载 top1 → 解析 → 证据）
                  </button>
                )}
              </div>
              {d.statusLine && statusView(d.statusLine, d.phase === "error")}
              {d.source === "cache_offline" && (
                <p className="ds-status"><span className="chip warn">离线回放 · tool_cache（联网后自动恢复）</span></p>
              )}
              {d.finalPaper && (
                <div className="ds-follow">
                  <Link className="ds-link" href={`/reader/${d.finalPaper}`}>
                    打开阅读器<ArrowRight size={14} />
                  </Link>
                  <Link className="ds-link" href="/chat">
                    去提问<ArrowRight size={14} />
                  </Link>
                </div>
              )}
            </div>
            {d.entries.length > 0 && (
              <div className="card ds-results">
                {d.entries.map((e, i) => entryRow(e, undefined, i))}
              </div>
            )}
            {d.phase === "idle" && (
              <div className="card card-in">
                <div className="ds-hint-row">
                  <span className="kv muted">试试:</span>
                  {["linear attention Mamba", "mixture of experts"].map((w) => (
                    <button key={w} className="mini-btn"
                      data-testid={`demo-search-${w.split(" ")[0]}`}
                      onClick={() => d.run(w)}>{w}</button>
                  ))}
                </div>
              </div>
            )}
          </>
        )}

        {zone === "refs" && (
          <>
            <div className="card">
              <h2>参考文献列表下钻</h2>
              <p className="ds-lead">
                粘贴 BibTeX / RIS / 逐行 DOI·arXiv·标题（S2 batch 补全后勾选入库）；
                或<b>从库内论文导入</b>——带「实质/背景/凑数」引用含金量标注与可逆过滤。
              </p>
              <textarea className="input ds-refs-in" value={d.refsText} onChange={(e) => d.setRefsText(e.target.value)}
                placeholder={"@article{bert, title={BERT: Pre-training...}, year={2019}}\n10.1109/CVPR.2016.90\narXiv:1706.03762"} />
              <div className="ds-acts-row">
                <button className="btn" onClick={d.runRefs} disabled={d.refsBusy}>
                  {d.refsBusy ? "解析中…" : "解析并补全"}
                </button>
                <select className="input" defaultValue=""
                  onChange={(e) => { if (e.target.value) void d.importLibRefs(e.target.value); }}>
                  <option value="">从库内论文导入参考文献…</option>
                  {d.papers.map((p) => (
                    <option key={p.id} value={p.id}>{(p.title || p.id).slice(0, 40)}</option>
                  ))}
                </select>
                {d.libRefs && (
                  <button type="button" className="mini-btn"
                    onClick={() => d.setHideCheap((v) => !v)}
                    title="可逆过滤：默认自动剔除「凑数引用」（权重 0.1）；点击恢复显示；无引用句条目保持中性态显示">
                    {d.hideCheap
                      ? `已自动剔除 ${d.libRefs.entries.length - d.visibleLibRefs.length} 条凑数引用（点击恢复）`
                      : `隐藏凑数引用（${d.libRefs.entries.length - d.visibleLibRefs.length} 条）`}
                  </button>
                )}
              </div>
              {d.refsNote && <p className="row-meta ds-status">{d.refsNote}</p>}
            </div>
            {d.libRefs && d.visibleLibRefs.map(({ entry: e, refIdx }, i) => {
              const q = d.libRefs!.quality[refIdx];
              return (
                <div className={`card card-in card-lift ds-ref${q?.cls === "perfunctory" ? " ds-ref-cheap" : ""}`}
                  key={e.arxiv_id || e.title || `lr-${i}`} style={{ ["--i" as string]: i }}>
                  <div className="row-item">
                    <div className="row-main">
                      <div className="row-title">{e.title}</div>
                      {e.authors.length > 0 && <p className="row-meta">{e.authors.join(" · ")}</p>}
                      <div className="ds-meta">
                        {q ? (
                          <span className={`chip ${q.cls === "substantive" ? "ok" : q.cls === "perfunctory" ? "warn" : ""}`}
                            title={`含金量 ${q.weight}（${q.mention_count} 处引用句）\n${(q.examples ?? []).join("\n——\n")}`}>
                            {q.cls === "substantive" ? "实质" : q.cls === "background" ? "背景" : "凑数"}
                          </span>
                        ) : (
                          <span className="row-meta">无引用句（中性）</span>
                        )}
                        {e.year ? <span className="chip">{e.year}</span> : null}
                        {e.venue ? <span className="chip">{e.venue}</span> : null}
                        {!e.arxiv_id && !e.doi && <span className="row-meta">无 arXiv/DOI（需手动获取）</span>}
                      </div>
                      {d.dlState && d.dlState.key === (e.arxiv_id || e.title) && (
                        <p className="row-meta">{d.dlState.msg}</p>
                      )}
                    </div>
                    <div className="row-actions">
                      {e.arxiv_id && (
                        <>
                          <span className="chip mono">{e.arxiv_id}</span>
                          <button className="mini-btn" onClick={() => void d.download(e)}>下载并解析</button>
                        </>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
            {!d.libRefs && d.entries.length > 0 && (
              <div className="card ds-results">
                {d.entries.map((e, i) => entryRow(e, `ref-${i}`, i))}
              </div>
            )}
          </>
        )}

        {zone === "track" && (
          <>
            <div className="card">
              <h2>arXiv 动态追踪（Sickle OAI-PMH / Atom 双通道）</h2>
              <div className="input-row ds-track-row">
                <input className="input ds-in-name" value={d.subName} onChange={(e) => d.setSubName(e.target.value)}
                  aria-label="订阅名"
                  placeholder="订阅名，如：线性注意力" />
                <select className="input" value={d.subType} onChange={(e) => d.setSubType(e.target.value as typeof d.subType)}>
                  <option value="keyword">关键词</option>
                  <option value="author">作者</option>
                  <option value="category">分类 (cs.CL…)</option>
                </select>
                <input className="input" value={d.subValue} onChange={(e) => d.setSubValue(e.target.value)}
                  aria-label="订阅值"
                  placeholder={d.subType === "category" ? "cs.CL" : d.subType === "author" ? "Yann LeCun" : "mamba attention"} />
                <button className="btn" onClick={() => void d.addSub()}>订阅</button>
                <button className="btn ghost" onClick={() => void d.refreshTrack()}>立即刷新</button>
              </div>
              {d.trackMsg && <p className="row-meta ds-status">{d.trackMsg}</p>}
              {d.subs.length > 0 && (
                <div className="ds-subs">
                  {d.subs.map((s) => (
                    <span key={s.id} className="chip" title={`类型 ${s.query_type} · 新条目 ${s.new_count ?? 0}`}>
                      <Pin size={12} /> {s.name}（{s.value}）· 新 {s.new_count ?? 0}
                      {/* 真 <button>：原 <a> 无 href 不可聚焦，键盘无法删除订阅（复位样式在 discover.css） */}
                      <button type="button" className="ds-sub-del"
                        aria-label={`删除订阅 ${s.name}`}
                        onClick={() => void d.delSub(s.id)}>
                        删除
                      </button>
                    </span>
                  ))}
                </div>
              )}
            </div>
            {d.items.length > 0 && (
              <div className="card ds-results">
                {d.items.map((it, i) => (
                  <div className="row-item card-in" key={it.id} style={{ ["--i" as string]: i }}>
                    <div className="row-main">
                      <div className="row-title">{it.title}</div>
                      <div className="ds-meta">
                        <span className="chip mono">{it.arxiv_id}</span>
                        <span className="chip">{it.published}</span>
                        {d.dlState?.key === it.arxiv_id && <span className="row-meta">{d.dlState.msg}</span>}
                      </div>
                    </div>
                    <div className="row-actions">
                      <button className="mini-btn" onClick={() => void d.ingestTracked(it)}>下载并解析</button>
                      <button className="mini-btn"
                        onClick={() => void d.dismissItem(it.id)}>
                        忽略
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
            {!d.items.length && (
              <div className="card">
                <div className="empty-state">
                  <p className="ds-note">暂无新条目——添加订阅后点「立即刷新」；后台线程每 6 小时自动增量刷新（水位线续跑）。</p>
                </div>
              </div>
            )}
          </>
        )}

        {zone === "rec" && (
          <>
            <div className="card">
              <h2>个性化推荐（本地库画像 · 可解释打分）</h2>
              <p className="ds-lead">
                打分 = 相关性 0.35 + 新近 0.20 + 引用含金量 0.20 + GitHub 复现 0.15 + 关键词 0.10；
                候选来自你的追踪订阅（不凭空编造）。「有用 / 不相关」反馈会实时重加权你的画像。
              </p>
              <button className="btn" onClick={() => void d.loadRecs(true)} disabled={d.recBusy}>
                {d.recBusy ? "打分中…" : "重新生成推荐"}
              </button>
              {d.recNote && <p className="row-meta ds-status">{d.recNote}</p>}
            </div>
            {d.recs.length > 0 && (
              <div className="card ds-results">
                {d.recs.map((r, i) => (
                  <div className="row-item card-in" key={r.id ?? i} style={{ ["--i" as string]: i }}>
                    <div className="row-main">
                      <div className="row-title">{r.title}</div>
                      <p className="ds-reason"><Spark size={14} /> {r.reason}</p>
                      <div className="ds-meta">
                        <span className="chip">推荐分 {Object.values(r.scores ?? {}).length
                          ? "见理由" : ""}</span>
                        {r.arxiv_id && <span className="chip mono">{r.arxiv_id}</span>}
                        {Object.entries(r.scores ?? {}).map(([k, v]) => (
                          <span key={k} className="chip"
                            title={`${k} 分量`}>{k} {v ?? "N/A"}</span>
                        ))}
                      </div>
                    </div>
                    {r.id && (
                      <div className="row-actions">
                        <button className={`mini-btn${d.voted[r.id] === 1 ? " ds-vote-yes" : ""}`}
                          onClick={() => void d.vote(r, 1)} disabled={d.voted[r.id] !== undefined} title="有用">
                          <ThumbsUp size={12} /> 有用
                        </button>
                        <button className={`mini-btn${d.voted[r.id] === -1 ? " ds-vote-no" : ""}`}
                          onClick={() => void d.vote(r, -1)} disabled={d.voted[r.id] !== undefined} title="不相关">
                          <ThumbsDown size={12} /> 不相关
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
            {!d.recs.length && !d.recBusy && (
              <div className="card">
                <div className="empty-state">
                  <p className="ds-note">暂无推荐——先到「arXiv 追踪」添加订阅并刷新，候选池有货后这里会给出带理由的推荐。</p>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
