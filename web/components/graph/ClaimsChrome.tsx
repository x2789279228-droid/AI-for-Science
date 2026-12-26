"use client";

/** 图谱页「论断图」模式的外壳件（V2 论断图谱）：论断图工具条（含信息条）/ 极性筛选行 /
 *  论断清单 + 冲突清单分区 / 论断抽屉。全部套图谱页既有基元（mini-btn / chip / badge /
 *  check-chip / drawer），与 KgChrome 同一套样式类名；默认的引用图视图不受影响。 */
import Link from "next/link";
import { useEffect, useRef } from "react";
import { X } from "@/components/icons";
import type { ClaimConflict, ClaimDetail, ClaimItem } from "@/lib/api";
import { GraphToolbarBase } from "@/components/graph/GraphChrome";
import type { GraphMode } from "@/features/graph/kgProject";
import {
  CLAIMS_EVIDENCE_STATUS_LABEL, CLAIMS_POLARITY_LABEL, CLAIMS_POLARITY_ORDER,
  CLAIMS_RELATION_LABEL, CLAIMS_SOURCE_LABEL, claimBrief, claimsFacts, claimsPolarityCounts,
} from "@/features/graph/claimsProject";

/** 极性 → 徽标色：肯定=绿、否定=红（冲突口径）、限定=橙、未知=灰。 */
export function claimPolarityBadge(polarity: string): string {
  return polarity === "positive" ? "badge ok"
    : polarity === "negative" ? "badge danger"
    : polarity === "qualified" ? "badge warn" : "badge gray";
}

/** 论断图工具条：与引用图 / 实体图工具条同款同序的公共段（见 GraphToolbarBase），无社区下拉与生成类动作。 */
export function ClaimsToolbar({ immersive, setImmersive, infoOpen, setInfoOpen, showPicker, setShowPicker,
  pickedIds, list, conflicts, detail, mode, onMode, onExportPng, onExportJson }: {
  immersive: boolean; setImmersive: (v: boolean) => void;
  infoOpen: boolean; setInfoOpen: React.Dispatch<React.SetStateAction<boolean>>;
  showPicker: boolean; setShowPicker: React.Dispatch<React.SetStateAction<boolean>>;
  pickedIds: string[];
  list: ClaimItem[] | null;
  conflicts: ClaimConflict[];
  detail: ClaimDetail | null;
  mode: GraphMode; onMode: (m: GraphMode) => void;
  onExportPng: () => void; onExportJson: () => void;
}) {
  return (
    <>
      <GraphToolbarBase
        immersive={immersive} setImmersive={setImmersive}
        infoOpen={infoOpen} setInfoOpen={setInfoOpen}
        showPicker={showPicker} setShowPicker={setShowPicker}
        pickedIds={pickedIds} mode={mode} onMode={onMode}
        onExportPng={onExportPng} onExportJson={onExportJson}
        infoTestid="claims-info" immersiveTestid="claims-immersive" infoPopId="claims-info-pop" />
      {infoOpen && list && (
        <div className="graph-info-pop" data-testid="claims-info-pop" id="claims-info-pop">
          {claimsFacts(list, conflicts, detail).map((f) => (
            <span key={f.label} className="chip num" title={f.title}>{f.label}</span>
          ))}
        </div>
      )}
    </>
  );
}

/** 极性筛选行（画布卡顶部，占引用图模式时间机的位置）：勾选 = 显示该极性；全部勾选 = 未筛选。
 *  筛选是纯前端投影（projectClaims），不重发请求。 */
export function ClaimsPolarityChips({ list, shown, onToggle }: {
  list: ClaimItem[]; shown: string[] | null; onToggle: (t: string) => void;
}) {
  const counts = claimsPolarityCounts(list);
  const hidden = CLAIMS_POLARITY_ORDER.length - (shown?.length ?? CLAIMS_POLARITY_ORDER.length);
  return (
    <div className="gp-type-bar" data-testid="claims-polarity-bar" role="group" aria-label="论断极性筛选">
      {CLAIMS_POLARITY_ORDER.map((t) => (
        <label key={t} className="check-chip" data-testid={`claims-polarity-${t}`}>
          <input type="checkbox" checked={!shown || shown.includes(t)} onChange={() => onToggle(t)} />
          <span>{CLAIMS_POLARITY_LABEL[t] ?? t} {counts[t] ?? 0}</span>
        </label>
      ))}
      <span className="stat-meta" data-testid="claims-polarity-meta">
        {hidden ? `已隐藏 ${hidden} 类 · 重新勾选即恢复` : "取消勾选 = 隐藏该极性论断"}
      </span>
    </div>
  );
}

/** 论断清单 + 冲突清单分区（画布卡之下）：行 = 截断文本 + 极性徽标 + 支持 / 冲突计数。
 *  点行开抽屉（与点画布节点等价——被「只画有关系边」投影纪律挡在画布外的论断从这里可及）；
 *  冲突行点击 → 在画布上高亮这对冲突的两端（再点一次取消）。 */
export function ClaimListPanel({ list, conflicts, selectedId, onPick, onHighlightConflict }: {
  list: ClaimItem[]; conflicts: ClaimConflict[]; selectedId: string | null;
  onPick: (id: string) => void;
  onHighlightConflict: (pair: readonly [string, string]) => void;
}) {
  return (
    <div className="card" data-testid="claims-list-card">
      <div className="gp-picker-head">
        <b>论断清单（{list.length}）</b>
        <span className="stat-meta">点击论断看证据 / 关系 / 冲突；画布只画有关系边的论断</span>
      </div>
      <div className="gp-picker-list">
        {list.map((c) => (
          <button key={c.id} type="button" className={`chip gp-pick${c.id === selectedId ? " accent" : ""}`}
            data-testid="claims-item" title={c.text_norm} onClick={() => onPick(c.id)}>
            <span className={claimPolarityBadge(c.polarity)}>
              {CLAIMS_POLARITY_LABEL[c.polarity] ?? c.polarity}
            </span>
            {claimBrief(c.text_norm)}
            <span className="stat-meta" title="支持证据数 / 冲突边数">支 {c.support_count} · 冲 {c.conflict_count}</span>
          </button>
        ))}
        {list.length === 0 && (
          <p className="kv" data-testid="claims-list-empty">库内还没有论断——导入论文完成解析后，后台抽取会在这里出现。</p>
        )}
      </div>
      <div className="gp-lineage" data-testid="claims-conflicts">
        <h2>冲突清单（{conflicts.length}）</h2>
        {conflicts.length === 0 && <p className="kv">没有 contradicts 关系——论断口径一致，或关系构建尚未覆盖。</p>}
        <p className="kv gp-lineage-row">
          {conflicts.slice(0, 24).map((cf) => (
            <button key={`${cf.src_claim_id}|${cf.dst_claim_id}`} type="button" className="chip gp-pick"
              data-testid="claims-conflict-item"
              title={`${claimBrief(cf.src_text)} ⇄ ${claimBrief(cf.dst_text)} · 点击在画布上高亮这对冲突`}
              onClick={() => onHighlightConflict([cf.src_claim_id, cf.dst_claim_id])}>
              <span className="badge danger">矛盾</span>
              {claimBrief(cf.src_text)} ⇄ {claimBrief(cf.dst_text)}
            </button>
          ))}
        </p>
        {conflicts.length > 24 && (
          <p className="stat-meta">仅显示前 24 对，其余 {conflicts.length - 24} 对见接口与 JSON 导出</p>
        )}
      </div>
    </div>
  );
}

/** 论断详情抽屉：点击论断节点 / 清单行右侧滑入，点遮罩 / 空白画布 / Esc 关闭（同一套抽屉基元）。
 *  相邻论断（关系边另一端）可点直接切换；证据带页码直达阅读器；关系行 = 关系名 + 置信度 + 来源徽标。 */
export function ClaimDrawer({ node, list, detail, detailErr, conflicts, onClose, onPick }: {
  node: ClaimItem; list: ClaimItem[]; detail: ClaimDetail | null; detailErr: string;
  conflicts: ClaimConflict[]; onClose: () => void; onPick: (id: string) => void;
}) {
  const drawerRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    drawerRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopImmediatePropagation();
      e.preventDefault();
      onClose();
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      prev?.focus?.();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 关系边另一端 / 冲突对方的文本：清单优先，清单外用冲突面的双方文本兜底，再退回 id
  const textOf = new Map<string, string>([
    ...list.map((c) => [c.id, c.text_norm] as const),
    ...conflicts.flatMap((c) => [
      [c.src_claim_id, c.src_text] as const, [c.dst_claim_id, c.dst_text] as const,
    ]),
  ]);
  const evidence = detail?.evidence ?? [];
  const edgesOut = detail?.edges_out ?? [];
  const edgesIn = detail?.edges_in ?? [];
  const nodeConflicts = conflicts.filter((c) => c.src_claim_id === node.id || c.dst_claim_id === node.id);
  const aliases = (detail?.aliases ?? []).filter((a) => a !== node.id);
  const pendingText = detailErr ? "详情加载失败，稍后重试。" : detail ? "无。" : "加载中…";
  const pct = (c: number) => `${Math.round(c * 100)}%`;
  const nameOf = (id: string) => claimBrief(textOf.get(id) ?? id, 24);

  /** 关系行：关系徽标（矛盾红 / 支持绿 / 其余灰）+ 对方论断 + 置信度 + 来源徽标（规则 / 模型），可点切换。 */
  const edgeRow = (id: string, relation: string, confidence: number, source: string, testid: string) => (
    <button key={`${testid}-${id}`} type="button" className="chip gp-pick" data-testid={testid}
      title={`${CLAIMS_RELATION_LABEL[relation] ?? relation} · 置信度 ${pct(confidence)} · 点击查看该论断`}
      onClick={() => onPick(id)}>
      <span className={`badge ${relation === "contradicts" ? "danger" : relation === "supports" ? "ok" : "gray"}`}>
        {CLAIMS_RELATION_LABEL[relation] ?? relation}
      </span>
      {nameOf(id)}
      <span className="stat-meta">{pct(confidence)} · {CLAIMS_SOURCE_LABEL[source] ?? source}</span>
    </button>
  );

  return (
    <>
      <div className="drawer-mask" onClick={onClose} />
      <aside className="drawer open gp-drawer" data-testid="claims-drawer"
        role="dialog" aria-modal="true" aria-label={`论断详情：${claimBrief(node.text_norm, 20)}`}
        ref={drawerRef} tabIndex={-1}>
        <div className="gp-drawer-head">
          <b className="gp-drawer-title" title={node.text_norm}>{node.text_norm}</b>
          <button className="mini-btn" onClick={onClose}>
            <X size={14} /> 关闭
          </button>
        </div>
        <div className="gp-drawer-body">
          <div className="gp-drawer-chips">
            <span className={claimPolarityBadge(node.polarity)}>
              {CLAIMS_POLARITY_LABEL[node.polarity] ?? (node.polarity || "极性未知")}
            </span>
            {node.paper_id && (
              <Link className="chip accent" href={`/reader/${node.paper_id}`} title="首证据归属论文">打开论文 →</Link>
            )}
            {detail?.scope && <span className="chip" title="抽取期标注的论断范围">{detail.scope}</span>}
            {node.conflict_count > 0 && <span className="badge danger">冲突 ×{node.conflict_count}</span>}
          </div>
          <div className="kv num gp-drawer-metrics">
            支持 <b>{node.support_count}</b> · 冲突 <b>{node.conflict_count}</b> ·
            证据 <b>{detail ? evidence.length : "…"}</b> 条
          </div>
          {aliases.length > 0 && (
            <div className="gp-lineage" data-testid="claims-aliases">
              <h2>近似合并</h2>
              <p className="kv gp-lineage-row">
                {aliases.map((a) => <span key={a} className="chip" title="近似合并账本（alias_hash）">{a.slice(0, 12)}</span>)}
              </p>
            </div>
          )}
          <h2>证据链</h2>
          {evidence.length === 0 && <p className="kv">{pendingText}</p>}
          {evidence.slice(0, 6).map((ev) => (
            <p key={ev.chunk_id} className="gp-quote" data-testid="claims-evidence">
              <Link className="gp-quote-src"
                href={`/reader/${ev.paper_id}${ev.page != null ? `?page=${ev.page}` : ""}`}
                title={`${ev.paper_id} · ${ev.chunk_id}`}>
                p{ev.page ?? "?"} · {claimBrief(ev.paper_id, 18)}
              </Link>
              {" "}{claimBrief(ev.quote, 120)}
              <span className={`badge ${ev.status === "supported" ? "ok"
                : ev.status === "needs_check" ? "warn" : "gray"}`}>
                {CLAIMS_EVIDENCE_STATUS_LABEL[ev.status] ?? (ev.status || "未标注")}
              </span>
            </p>
          ))}
          <h2>关系（出边 →）</h2>
          <p className="kv gp-lineage-row" data-testid="claims-edges-out">
            {edgesOut.length === 0 ? pendingText
              : edgesOut.map((e) => edgeRow(e.dst_claim_id, e.relation, e.confidence, e.relation_source, "claims-edge-out"))}
          </p>
          <h2>关系（← 入边）</h2>
          <p className="kv gp-lineage-row" data-testid="claims-edges-in">
            {edgesIn.length === 0 ? pendingText
              : edgesIn.map((e) => edgeRow(e.src_claim_id, e.relation, e.confidence, e.relation_source, "claims-edge-in"))}
          </p>
          <h2>冲突</h2>
          {nodeConflicts.length === 0 && <p className="kv">没有涉及本论断的 contradicts 关系。</p>}
          <p className="kv gp-lineage-row">
            {nodeConflicts.map((cf) => {
              const other = cf.src_claim_id === node.id ? cf.dst_claim_id : cf.src_claim_id;
              return (
                <span key={`${cf.src_claim_id}|${cf.dst_claim_id}`} className="chip"
                  data-testid="claims-drawer-conflict"
                  title={`${claimBrief(cf.src_text)} ⇄ ${claimBrief(cf.dst_text)}`}>
                  <span className="badge danger">矛盾</span>
                  {nameOf(other)} · {pct(cf.confidence)} · {CLAIMS_SOURCE_LABEL[cf.relation_source] ?? cf.relation_source}
                </span>
              );
            })}
          </p>
        </div>
      </aside>
    </>
  );
}
