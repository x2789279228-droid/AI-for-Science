"use client";

/** 图谱页「实体图」模式的外壳件（GraphRAG 四通道检索 · 段 6）：实体图工具条（含信息条）/
 *  类型筛选行 / 实体抽屉。全部套图谱页既有基元（mini-btn / chip / badge / check-chip / drawer），
 *  默认的引用图视图不受影响。 */
import Link from "next/link";
import { useEffect, useRef } from "react";
import { X } from "@/components/icons";
import type { KgCommunity, KgEntityDetail, KgEntityType, KgNode, KgPayload } from "@/lib/api";
import { GraphToolbarBase } from "@/components/graph/GraphChrome";
import type { GraphMode } from "@/features/graph/kgProject";
import {
  KG_SOURCE_LABEL, KG_SUMMARY_LABEL, KG_TYPE_LABEL, KG_TYPE_ORDER, kgFacts, kgTypeCounts,
} from "@/features/graph/kgProject";
import { EvidenceText, nodeLabel } from "@/features/graph/labels";

/** 实体图工具条：与引用图工具条同款同序的公共段（见 GraphToolbarBase），无社区下拉与生成类动作。 */
export function KgToolbar({ immersive, setImmersive, infoOpen, setInfoOpen, showPicker, setShowPicker,
  pickedIds, payload, mode, onMode, onExportPng, onExportJson }: {
  immersive: boolean; setImmersive: (v: boolean) => void;
  infoOpen: boolean; setInfoOpen: React.Dispatch<React.SetStateAction<boolean>>;
  showPicker: boolean; setShowPicker: React.Dispatch<React.SetStateAction<boolean>>;
  pickedIds: string[];
  payload: KgPayload | null;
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
        infoTestid="kg-info" immersiveTestid="kg-immersive" infoPopId="kg-info-pop" />
      {infoOpen && payload && (
        <div className="graph-info-pop" data-testid="kg-info-pop" id="kg-info-pop">
          {kgFacts(payload).map((f) => (
            <span key={f.label} className="chip num" title={f.title}>{f.label}</span>
          ))}
        </div>
      )}
    </>
  );
}

/** 类型筛选行（画布卡顶部，占引用图模式时间机的位置）：勾选 = 显示该类；全部勾选 = 未筛选。 */
export function KgTypeChips({ payload, shown, onToggle }: {
  payload: KgPayload; shown: KgEntityType[] | null; onToggle: (t: KgEntityType) => void;
}) {
  const counts = kgTypeCounts(payload);
  const hidden = KG_TYPE_ORDER.length - (shown?.length ?? KG_TYPE_ORDER.length);
  return (
    <div className="gp-type-bar" data-testid="kg-type-bar" role="group" aria-label="实体类型筛选">
      {KG_TYPE_ORDER.map((t) => (
        <label key={t} className="check-chip" data-testid={`kg-type-${t}`}>
          <input type="checkbox" checked={!shown || shown.includes(t)} onChange={() => onToggle(t)} />
          <span>{KG_TYPE_LABEL[t]} {counts[t]}</span>
        </label>
      ))}
      <span className="stat-meta" data-testid="kg-type-meta">
        {hidden ? `已隐藏 ${hidden} 类 · 重新勾选即恢复` : "取消勾选 = 隐藏该类实体"}
      </span>
    </div>
  );
}

/** 实体详情抽屉：点击实体节点右侧滑入，点遮罩 / 空白画布 / Esc 关闭（与论文抽屉同一套抽屉基元）。
 *  相邻实体可点（直接切换到该实体）；社区摘要带 [E#] 锚点，证据块直达阅读器页码。 */
export function KgEntityDrawer({ node, detail, detailErr, communities, onClose, onPick }: {
  node: KgNode; detail: KgEntityDetail | null; detailErr: string;
  communities: KgCommunity[]; onClose: () => void; onPick: (id: string) => void;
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

  const community = communities.find((c) => c.id === node.community) ?? null;
  const commInfo = detail?.community_info ?? null;
  const commLabel = commInfo?.label || community?.label || "";
  const summary = commInfo?.summary || community?.summary || "";
  const summaryStatus = commInfo?.summary_status ?? community?.summary_status ?? "pending";
  const aliases = (detail?.aliases ?? node.aliases).filter((a) => a !== node.name);
  const papers = detail?.papers ?? [];
  const neighbors = detail?.neighbors ?? [];
  const chunks = detail?.chunks ?? [];
  const pendingText = detailErr ? "详情加载失败，稍后重试。" : detail ? "无。" : "加载中…";

  return (
    <>
      <div className="drawer-mask" onClick={onClose} />
      <aside className="drawer open gp-drawer" data-testid="kg-drawer"
        role="dialog" aria-modal="true" aria-label={`实体详情：${node.name}`}
        ref={drawerRef} tabIndex={-1}>
        <div className="gp-drawer-head">
          <b className="gp-drawer-title" title={node.name}>{node.name}</b>
          <button className="mini-btn" onClick={onClose}>
            <X size={14} /> 关闭
          </button>
        </div>
        <div className="gp-drawer-body">
          <div className="gp-drawer-chips">
            <span className="badge ok">{KG_TYPE_LABEL[node.type]}</span>
            <span className="chip" title="实体来源：种子词表（人工）> 模型抽取 > 规则发现（提示语投票，类型可信度有限）">
              {KG_SOURCE_LABEL[node.source]}
            </span>
            {commLabel && (
              <span className="chip"
                title={`实体社区（共现图的 Louvain 划分${community ? `，${community.member_count} 个实体` : ""}）`}>
                {commLabel}
              </span>
            )}
          </div>
          <div className="kv num gp-drawer-metrics">
            提及 <b>{node.mention_count}</b> · 论文 <b>{node.paper_count}</b> · 关联度 <b>{node.degree}</b>
          </div>
          {aliases.length > 0 && (
            <div className="gp-lineage" data-testid="kg-aliases">
              <h2>别名</h2>
              <p className="kv gp-lineage-row">
                {aliases.map((a) => <span key={a} className="chip">{a}</span>)}
              </p>
            </div>
          )}
          {node.description && <p className="kv gp-role-reason">{node.description}</p>}
          <div className="gp-lineage" data-testid="kg-community-summary">
            <h2>社区摘要</h2>
            {summary
              ? <EvidenceText text={summary} anchors={community?.anchors ?? {}} />
              : <p className="kv">{KG_SUMMARY_LABEL[summaryStatus]}</p>}
          </div>
          <h2>出现论文</h2>
          {papers.length === 0 && <p className="kv">{pendingText}</p>}
          <p className="kv gp-lineage-row">
            {papers.map((p) => (
              <Link key={p.id} className="chip accent" href={`/reader/${p.id}`} title={p.title}>
                {nodeLabel(p.title)} · {p.mentions} 次
              </Link>
            ))}
          </p>
          <h2>相邻实体</h2>
          {neighbors.length === 0 && <p className="kv">{pendingText}</p>}
          <p className="kv gp-lineage-row">
            {neighbors.slice(0, 12).map((nb) => (
              <button key={nb.id} type="button" className="chip gp-pick" data-testid="kg-neighbor"
                title={`${nb.relation} · 权重 ${nb.weight} · 点击查看该实体`}
                onClick={() => onPick(nb.id)}>
                {nb.name}
              </button>
            ))}
          </p>
          <h2>证据块</h2>
          {chunks.length === 0 && <p className="kv">{pendingText}</p>}
          {chunks.slice(0, 4).map((c) => (
            <p key={c.chunk_id} className="gp-quote" data-testid="kg-chunk">
              <Link className="gp-quote-src" href={`/reader/${c.paper_id}?page=${c.page}`}
                title={c.section_path}>p{c.page} · §{c.section_path}</Link>
              {" "}{c.text.replace(/\s+/g, " ").slice(0, 120)}…
            </p>
          ))}
        </div>
      </aside>
    </>
  );
}
